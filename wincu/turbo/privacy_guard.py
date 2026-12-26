"""Pre-JPEG Privacy Guard: Password Manager Blackout, Private Single-App Masking, WDA_EXCLUDEFROMCAPTURE & Secret Log Scrubbing."""

from __future__ import annotations

from ctypes import wintypes
import re
import time
from typing import Any

from PIL import Image, ImageDraw

from .. import win32_core
from . import secret_store

# Windows 10 2004+ / Windows 11 Display Affinity flag: keeps HUD/Overlay visible on monitor while 100% invisible to DXGI capture!
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

PASSWORD_MANAGER_PROCESSES: set[str] = {
    "1password.exe",
    "bitwarden.exe",
    "keepass.exe",
    "keepassxc.exe",
    "dashlane.exe",
    "lastpass.exe",
    "protonpass.exe",
    "nordpass.exe",
    "enpass.exe",
    "roboform.exe",
    "credentialuibroker.exe",
    "consent.exe",
    "keychain.exe",
}

PASSWORD_TITLE_HINTS: tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keepass",
    "proton pass",
    "dashlane",
    "lastpass",
    "windows security",
    "windows güvenliği",
    "credential manager",
    "kimlik bilgileri yöneticisi",
    "password manager",
    "parola yöneticisi",
)


def apply_exclude_from_capture(hwnd: int, enable: bool = True) -> bool:
    """Hide a floating HUD/overlay window from DXGI & screen capture while keeping it fully visible to the user."""
    if not hwnd:
        return False
    try:
        win32_core.user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        win32_core.user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        flag = WDA_EXCLUDEFROMCAPTURE if enable else WDA_NONE
        return bool(win32_core.user32.SetWindowDisplayAffinity(int(hwnd), flag))
    except Exception:
        return False


def _is_sensitive_window(win: dict[str, Any], extra_excluded: list[str] | None = None) -> bool:
    proc = (win.get("process") or "").strip().lower()
    title = (win.get("title") or "").strip().lower()
    if proc in PASSWORD_MANAGER_PROCESSES:
        return True
    if any(h in title for h in PASSWORD_TITLE_HINTS):
        return True
    for pat in extra_excluded or []:
        p = str(pat).strip().lower()
        if p and (p in proc or p in title):
            return True
    return False


def _clip_rect(rect: dict[str, int], screen_rect: dict[str, int], img_w: int, img_h: int) -> tuple[int, int, int, int] | None:
    sx = int(screen_rect["x"])
    sy = int(screen_rect["y"])
    x1 = max(0, int(rect.get("x", 0)) - sx)
    y1 = max(0, int(rect.get("y", 0)) - sy)
    x2 = min(img_w, x1 + max(0, int(rect.get("width", 0))))
    y2 = min(img_h, y1 + max(0, int(rect.get("height", 0))))
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def redact_frame(
    pil_img: Image.Image,
    screen_rect: dict[str, int],
    *,
    redact_passwords: bool = True,
    excluded_apps: list[str] | None = None,
    private_app: str = "",
    windows_override: list[dict[str, Any]] | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """
    Pre-JPEG privacy masking (<2 ms):
      - Private Single-App Mode: masks everything outside the chosen app's visible windows to #000000.
      - Full-Screen Mode: blacks out password managers + user-excluded windows before JPEG encoding.
    """
    t0 = time.perf_counter()
    priv_q = (private_app or "").strip().lower()
    if not redact_passwords and not excluded_apps and not priv_q:
        return pil_img, {"redacted_count": 0, "redacted_windows": [], "private_mode": False, "redact_ms": 0.0}

    wins = windows_override if windows_override is not None else win32_core.list_windows(include_all=False)
    img_w, img_h = pil_img.size

    # 1. Private Single-App Mode: NEVER leak pixels outside the chosen app!
    if priv_q:
        matched = [
            w
            for w in wins
            if not w.get("minimized")
            and priv_q in f"{w.get('title', '')} {w.get('process', '')}".lower()
            and not _is_sensitive_window(w, excluded_apps if redact_passwords else None)
        ]
        masked = Image.new("RGB", (img_w, img_h), (0, 0, 0))
        kept_names: list[str] = []
        for w in matched:
            box = _clip_rect(w.get("rect") or {}, screen_rect, img_w, img_h)
            if box is not None:
                crop = pil_img.crop(box)
                masked.paste(crop, (box[0], box[1]))
                kept_names.append(str(w.get("title") or w.get("process") or "")[:40])
        return masked, {
            "redacted_count": 0 if kept_names else 1,
            "redacted_windows": [],
            "private_mode": True,
            "private_app": private_app,
            "private_kept": kept_names,
            "private_app_missing": len(kept_names) == 0,
            "redact_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # 2. Standard Mode: black out password managers & user-excluded windows directly in RAM
    boxes: list[tuple[tuple[int, int, int, int], str]] = []
    for w in wins:
        if w.get("minimized"):
            continue
        is_sens = _is_sensitive_window(w, excluded_apps) if redact_passwords else any(
            str(p).strip().lower() in f"{w.get('title', '')} {w.get('process', '')}".lower()
            for p in (excluded_apps or [])
            if str(p).strip()
        )
        if not is_sens:
            continue
        box = _clip_rect(w.get("rect") or {}, screen_rect, img_w, img_h)
        if box is not None:
            boxes.append((box, str(w.get("process") or w.get("title") or "sensitive")[:40]))

    if not boxes:
        return pil_img, {"redacted_count": 0, "redacted_windows": [], "private_mode": False, "redact_ms": round((time.perf_counter() - t0) * 1000.0, 2)}

    out = pil_img.copy()
    draw = ImageDraw.Draw(out)
    names: list[str] = []
    for box, label in boxes:
        draw.rectangle(box, fill=(0, 0, 0))
        names.append(label)
    return out, {
        "redacted_count": len(boxes),
        "redacted_windows": names,
        "private_mode": False,
        "redact_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_SENSITIVE_FIELD_HINTS = ("password", "parola", "şifre", "sifre", "pin", "otp", "passcode", "secret", "token", "login", "giriş")


def redact_typed_for_log(text: str, active_window: str = "") -> str:
    """Never write passwords, card numbers, or API keys into session logs or task history."""
    if not text:
        return ""
    win_l = (active_window or "").lower()
    if any(h in win_l for h in _SENSITIVE_FIELD_HINTS):
        return f"[typed {len(text)} chars: sensitive_window]"
    if _CARD_RE.search(text):
        return f"[typed {len(text)} chars: redacted_number]"
    scrubbed = secret_store.scrub_secrets(text)
    if scrubbed != text:
        return f"[typed {len(text)} chars: redacted_secret]"
    return text[:60] + ("…" if len(text) > 60 else "")
