"""Native Windows DPAPI Encrypted Secret Vault + JSON Settings Store (zero extra dependencies)."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
STATE_DIR = ROOT / ".cu_state"
SECRETS_PATH = STATE_DIR / "secrets.dpapi.json"
SETTINGS_PATH = STATE_DIR / "settings.json"

CRYPTPROTECT_UI_FORBIDDEN = 0x01

DEFAULT_SETTINGS: dict[str, Any] = {
    "operating_mode": "drive",       # drive | guide | dry_run
    "safety_level": "auto",          # safe | auto | turbo
    "planner_provider": "auto",      # auto | gemini | openai | anthropic | openrouter | opencode | deepseek | ollama | lmstudio | custom
    "planner_model": "",
    "planner_base_url": "",
    "live_model": "",
    "privacy_redact_passwords": True,
    "exclude_hud_from_capture": True,
    "private_app": "",
    "excluded_apps": [],
    "show_virtual_cursor": True,
    "auto_warm_sniper": True,
}

PROVIDER_ENV_MAP: dict[str, list[str]] = {
    "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
    "openai": ["OPENAI_API_KEY"],
    "anthropic": ["ANTHROPIC_API_KEY"],
    "openrouter": ["OPENROUTER_API_KEY"],
    "opencode": ["OPENCODE_API_KEY"],
    "deepseek": ["DEEPSEEK_API_KEY"],
    "custom": ["WINCU_CUSTOM_API_KEY", "OPENAI_API_KEY"],
}


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _dpapi_protect(plaintext: str) -> str:
    """Encrypt a UTF-8 string using Windows DPAPI bound to the current user profile."""
    raw = plaintext.encode("utf-8")
    if not raw:
        return ""
    if os.name != "nt":
        # Non-Windows fallback (CI/testing only)
        return "plain:" + base64.b64encode(raw).decode("ascii")

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    buf = (ctypes.c_byte * len(raw)).from_buffer_copy(raw)
    in_blob = _DATA_BLOB(len(raw), buf)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "wincu-live",
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptProtectData failed (err={ctypes.get_last_error()})")
    try:
        enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return "dpapi:" + base64.b64encode(enc).decode("ascii")
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(token: str) -> str:
    """Decrypt a Windows DPAPI protected string."""
    if not token:
        return ""
    if token.startswith("plain:"):
        return base64.b64decode(token[6:]).decode("utf-8", errors="replace")
    if not token.startswith("dpapi:"):
        return ""
    if os.name != "nt":
        return ""

    enc = base64.b64decode(token[6:])
    if not enc:
        return ""
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    buf = (ctypes.c_byte * len(enc)).from_buffer_copy(enc)
    in_blob = _DATA_BLOB(len(enc), buf)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        return ""
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8", errors="replace")
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _read_dpapi_store(path: Path = SECRETS_PATH) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_secret(name: str, value: str, path: Path = SECRETS_PATH) -> None:
    """Save or clear an encrypted secret in the DPAPI vault."""
    key = name.strip().lower()
    if not key:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    store = _read_dpapi_store(path)
    val = value.strip()
    if not val:
        store.pop(key, None)
    else:
        store[key] = _dpapi_protect(val)
    path.write_text(json.dumps(store, indent=2), encoding="utf-8")


def _read_legacy_env(env_file: Path, keys: list[str]) -> str:
    if not env_file.exists():
        return ""
    try:
        for raw in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() in keys:
                val = v.strip().strip('"').strip("'")
                if val:
                    return val
    except Exception:
        pass
    return ""


def get_secret(provider: str, explicit: str | None = None, path: Path = SECRETS_PATH) -> str:
    """Resolve API key cleanly: explicit -> env var -> DPAPI vault -> legacy .cu_state/*.env."""
    if explicit and explicit.strip() and explicit.strip() != "local":
        return explicit.strip()
    prov = provider.strip().lower()
    env_names = PROVIDER_ENV_MAP.get(prov, [f"{prov.upper()}_API_KEY"])
    for ev in env_names:
        v = os.environ.get(ev, "").strip()
        if v:
            return v
    store = _read_dpapi_store(path)
    if prov in store:
        dec = _dpapi_unprotect(store[prov])
        if dec:
            return dec
    # Backward compatibility with .cu_state/gemini.env & .cu_state/opencode.env
    if prov == "gemini":
        return _read_legacy_env(STATE_DIR / "gemini.env", ["GEMINI_API_KEY", "GOOGLE_API_KEY"])
    if prov == "opencode":
        return _read_legacy_env(STATE_DIR / "opencode.env", ["OPENCODE_API_KEY"])
    return ""


def list_configured_providers(path: Path = SECRETS_PATH) -> dict[str, bool]:
    """Return provider -> configured bool without ever exposing key values."""
    return {p: bool(get_secret(p, path=path)) for p in PROVIDER_ENV_MAP}


def load_settings(path: Path = SETTINGS_PATH) -> dict[str, Any]:
    cfg = dict(DEFAULT_SETTINGS)
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def save_settings(updates: dict[str, Any], path: Path = SETTINGS_PATH) -> dict[str, Any]:
    cfg = load_settings(path)
    cfg.update(updates)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    return cfg


_KEY_PATTERNS = re.compile(
    r"(AIza[0-9A-Za-z_\-]{20,}|AQ\.[0-9A-Za-z._\-]{16,}|oc_[0-9A-Za-z_\-]{16,}|sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|Bearer\s+[A-Za-z0-9._\-]{16,})",
    re.IGNORECASE,
)


def scrub_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """Scrub API keys, bearer tokens, and known secret values before logging or displaying errors."""
    if not text:
        return ""
    out = _KEY_PATTERNS.sub("[REDACTED_KEY]", text)
    for sec in extra_secrets or []:
        if sec and len(sec) >= 8 and sec in out:
            out = out.replace(sec, "[REDACTED_KEY]")
    return out
