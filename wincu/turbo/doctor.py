"""System Readiness & Diagnostics (`wincu-live doctor` / `turbo.cmd doctor [--ping]`)."""

from __future__ import annotations

from pathlib import Path
import platform
import time
from typing import Any

import httpx

from .. import win32_core
from . import app_notes, dxgi_capture, providers, secret_store, voice_engine

ROOT = Path(__file__).resolve().parent.parent.parent


def _probe_http(url: str, timeout: float = 0.35) -> bool:
    try:
        r = httpx.get(url, timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False


def run_doctor(ping: bool = False, probe_capture: bool = True) -> dict[str, Any]:
    """Inspect OS, DPI, DXGI, WASAPI mic, local Vulkan sniper, DPAPI keys, local LLM servers, and settings."""
    t0 = time.perf_counter()
    dpi_mode = win32_core.enable_dpi_awareness()
    problems: list[str] = []
    checks: dict[str, Any] = {}

    # 1. OS & Desktop access
    desktop = win32_core.check_input_desktop()
    checks["os"] = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "dpi_mode": dpi_mode,
        "elevated": win32_core.is_current_process_elevated(),
        "desktop_accessible": desktop.get("accessible", False),
        "desktop_name": desktop.get("desktop"),
        "isolated_desktop": desktop.get("isolated_desktop", False),
    }
    if not desktop.get("accessible"):
        problems.append("Desktop not interactive (isolated/UAC desktop) — run from your normal Windows terminal.")

    # 2. DXGI Capture probe
    if probe_capture and desktop.get("accessible"):
        try:
            st = dxgi_capture.TurboScreenStream(prefer_dxgi=True)
            pkt = st.grab(timeout_ms=40)
            st.close()
            checks["capture"] = {
                "ok": True,
                "backend": pkt.backend,
                "size": [pkt.width, pkt.height],
                "capture_ms": pkt.capture_ms,
                "fallback_reason": getattr(st, "dxgi_fallback_reason", None),
            }
        except Exception as exc:
            checks["capture"] = {"ok": False, "error": str(exc)[:140]}
            problems.append(f"Screen capture probe failed: {exc}")
    else:
        checks["capture"] = {"ok": None, "skipped": True}

    # 3. WASAPI Microphone check
    try:
        dev_idx, sr, label = voice_engine.select_best_input_device()
        checks["microphone"] = {"ok": True, "device_index": dev_idx, "sample_rate": sr, "label": label}
    except Exception as exc:
        checks["microphone"] = {"ok": False, "error": str(exc)[:140]}
        problems.append(f"Microphone check failed: {exc}")

    # 4. Local Vulkan Runtime + Holo-3.1 GGUF Sniper
    srv_exe = ROOT / "runtime" / "llama-vulkan" / "llama-server.exe"
    m08 = ROOT / "models" / "Holo-3.1-0.8B" / "Holo-3.1-0.8B.Q8_0.gguf"
    m4 = ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.Q4_K_M.gguf"
    checks["local_sniper"] = {
        "llama_vulkan_exe": srv_exe.exists(),
        "holo_0_8b_gguf": m08.exists(),
        "holo_4b_gguf": m4.exists(),
        "running_on_8081": _probe_http("http://127.0.0.1:8081/health"),
    }
    if not srv_exe.exists() or not m08.exists():
        problems.append("Local 0.8B Vulkan sniper not installed yet — run `python setup_models.py` (optional; cloud fallback works without it).")

    w_exe, w_mdl = voice_engine.find_local_vulkan_whisper()
    checks["local_stt"] = {
        "whisper_vulkan_exe": w_exe is not None,
        "model_name": w_mdl.name if w_mdl else None,
        "running_on_8082": _probe_http("http://127.0.0.1:8082/"),
    }

    # 5. Local LLM Servers (Ollama / LM Studio / Chrome CDP)
    checks["local_services"] = {
        "ollama_11434": _probe_http("http://127.0.0.1:11434/api/tags"),
        "lmstudio_1234": _probe_http("http://127.0.0.1:1234/v1/models"),
        "chrome_cdp_9222": _probe_http("http://127.0.0.1:9222/json"),
    }

    # 6. API Keys (boolean presence ONLY — NEVER expose values!) & Settings
    configured = secret_store.list_configured_providers()
    settings = secret_store.load_settings()
    checks["providers"] = configured
    checks["settings"] = {
        "operating_mode": settings.get("operating_mode"),
        "safety_level": settings.get("safety_level"),
        "planner_provider": settings.get("planner_provider"),
        "privacy_redact_passwords": settings.get("privacy_redact_passwords"),
        "exclude_hud_from_capture": settings.get("exclude_hud_from_capture"),
        "private_app": settings.get("private_app") or "(full screen)",
        "app_notes_count": sum(len(v) for v in app_notes.load_app_notes().values()),
    }
    if not any(configured.values()) and not checks["local_services"]["ollama_11434"] and not checks["local_services"]["lmstudio_1234"]:
        problems.append("No cloud API key or local Ollama/LM Studio server found — launch `skydive.cmd --demo` for zero-key preview or open Settings (⚙).")

    # 7. Optional live 16-token API ping
    if ping:
        pl = providers.UniversalVisionPlanner()
        checks["planner_ping"] = pl.ping() if pl.is_configured else {"ok": False, "error": "planner_not_configured"}
        pl.close()

    return {
        "ok": len([p for p in problems if "optional" not in p.lower()]) == 0,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "checks": checks,
        "problems": problems,
    }


def format_doctor_report(rep: dict[str, Any]) -> str:
    c = rep["checks"]
    lines = [
        "=== wincu-live doctor ===",
        f"  OS / Python     : {c['os']['platform']} | Python {c['os']['python']}",
        f"  DPI / Desktop   : {c['os']['dpi_mode']} | accessible={c['os']['desktop_accessible']} ({c['os']['desktop_name']})",
    ]
    cap = c["capture"]
    if cap.get("skipped"):
        lines.append("  Capture         : skipped (non-interactive desktop)")
    elif cap.get("ok"):
        lines.append(f"  Capture         : OK ({cap['backend']} {cap['size'][0]}x{cap['size'][1]} in {cap['capture_ms']}ms)")
    else:
        lines.append(f"  Capture         : FAIL ({cap.get('error')})")

    mic = c["microphone"]
    lines.append(f"  Microphone      : {'OK — ' + str(mic.get('label')) if mic.get('ok') else 'FAIL — ' + str(mic.get('error'))}")

    sn = c["local_sniper"]
    lines.append(
        f"  Local 0.8B GPU  : vulkan_exe={'YES' if sn['llama_vulkan_exe'] else 'NO'} | "
        f"0.8B={'YES' if sn['holo_0_8b_gguf'] else 'NO'} | 4B={'YES' if sn['holo_4b_gguf'] else 'NO'} | live={sn['running_on_8081']}"
    )
    stt_c = c.get("local_stt") or {}
    lines.append(
        f"  Local STT GPU   : whisper_vulkan={'YES' if stt_c.get('whisper_vulkan_exe') else 'NO'} | "
        f"model={stt_c.get('model_name') or 'CPU fallback'} | live={stt_c.get('running_on_8082', False)}"
    )
    ls = c["local_services"]
    lines.append(f"  Local Services  : Ollama={ls['ollama_11434']} | LMStudio={ls['lmstudio_1234']} | ChromeCDP={ls['chrome_cdp_9222']}")

    provs = [k for k, v in c["providers"].items() if v]
    lines.append(f"  API Keys Set    : {', '.join(provs) if provs else '(none — use Settings ⚙ or --demo)'}")

    st = c["settings"]
    lines.append(
        f"  Mode & Privacy  : mode={st['operating_mode']} | safety={st['safety_level']} | "
        f"pwd_redact={st['privacy_redact_passwords']} | hud_hidden={st['exclude_hud_from_capture']} | private={st['private_app']}"
    )
    if "planner_ping" in c:
        pg = c["planner_ping"]
        lines.append(f"  Planner Ping    : {'OK ' + str(pg.get('wall_ms')) + 'ms (' + str(pg.get('provider')) + ':' + str(pg.get('model')) + ')' if pg.get('ok') else 'FAIL — ' + str(pg.get('error'))}")

    if rep["problems"]:
        lines.append("\nAction items:")
        for p in rep["problems"]:
            lines.append(f"  - {p}")
    else:
        lines.append("\nAll systems ready! Launch with: skydive.cmd")
    return "\n".join(lines)
