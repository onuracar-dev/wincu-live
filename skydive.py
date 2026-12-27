#!/usr/bin/env python3
"""Launcher for wincu-live Floating Obsidian Glass Dock + Voice/Vision Engine."""

from __future__ import annotations

import argparse
import sys

from wincu import win32_core

win32_core.enable_dpi_awareness()

from wincu.turbo import doctor
from wincu.turbo.skydive_ui import launch_skydive_ui


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="wincu-live: Low-Latency Windows 11 Live Voice + Vision Computer-Use Dock")
    ap.add_argument(
        "--preset",
        choices=["ds41", "ds-local", "local", "local-4b", "guide", "live", "hybrid", "fast", "byom", "demo"],
        default=None,
        help="Ready-made mode preset: ds41 (Zero-Gemini 100%% DeepSeek v4.1 Flash + screen text replies), ds-local (Zero-Gemini DeepSeek v4.1 + local 0.8B Hi-Res Sniper), local (0.8B offline 1440x810), guide (visual arrows + text), live (Gemini Live + DeepSeek v4.1), hybrid, fast, byom, demo",
    )
    ap.add_argument("--model", choices=["DS-4.1", "DS+0.8B", "HYBRID", "G-LIVE", "G-FAST", "BYOM", "HAIKU", "LUNA", "0.8B", "4B", "DEMO"], default="DS-4.1", help="Starting backend mode (default: DS-4.1 -> auto-falls back to HYBRID/G-LIVE/0.8B/DEMO)")
    ap.add_argument("--mode", choices=["drive", "guide", "dry_run"], default=None, help="Operating mode: drive (real input), guide (visual arrows/circles only), dry_run (preview)")
    ap.add_argument("--demo", action="store_true", help="Launch in Zero-Key Demo mode (0-API instant commands + Guide overlay showcase)")
    ap.add_argument("--doctor", action="store_true", help="Run readiness diagnostics (DXGI, WASAPI mic, local 0.8B, API keys) and exit")
    ap.add_argument("--ping", action="store_true", help="With --doctor, also send a short 16-token connectivity ping to the configured planner")
    ap.add_argument("--stt", choices=["auto", "vulkan", "turbo", "small", "medium", "base", "tiny", "gemini"], default="auto", help="STT engine: auto (100%% local RX/Vulkan whisper-large-v3-turbo if installed, else local faster-whisper turbo), vulkan, turbo, small, medium, base, tiny, or gemini (opt-in cloud)")
    ap.add_argument("--port", type=int, default=8081, help="Local llama-server Vulkan port")
    ap.add_argument("--running", action="store_true", help="Attach to already-running llama-server on --port")
    ap.add_argument("--dry-run", action="store_true", help="Start in safe preview mode (draws target rings without clicking)")
    ap.add_argument("--cdp-port", type=int, default=9222, help="Chrome DevTools Protocol port for zero-pixel DOM")
    ap.add_argument("--provider", default=None, help="BYOM vision provider (auto, gemini, opencode, openai, anthropic, openrouter, deepseek, ollama, lmstudio, custom)")
    ap.add_argument("--planner-url", default=None, help="OpenAI-compatible planner base URL")
    ap.add_argument("--planner-model", default=None, help="Planner model ID")
    ap.add_argument("--planner-key", default=None, help="Planner API key (or save via Settings ⚙ in DPAPI vault)")
    ap.add_argument("--gemini-key", default=None, help="Gemini API key (default: DPAPI vault, GEMINI_API_KEY, or .cu_state/gemini.env)")
    ap.add_argument("--gemini-model", default=None, help="Gemini Live model ID (default: auto-discover newest Live model)")
    ap.add_argument("--record", default=None, help="Optional folder to record QLoRA trajectories")
    args = ap.parse_args(argv)

    if args.doctor:
        rep = doctor.run_doctor(ping=args.ping)
        print(doctor.format_doctor_report(rep))
        return 0 if rep["ok"] else 1

    preset_map = {
        "ds41": ("DS-4.1", None, False),
        "ds-local": ("DS+0.8B", None, False),
        "local": ("0.8B", None, False),
        "local-4b": ("4B", None, False),
        "guide": ("DS-4.1", "guide", False),
        "live": ("G-LIVE", None, False),
        "hybrid": ("HYBRID", None, False),
        "fast": ("G-FAST", None, False),
        "byom": ("BYOM", None, False),
        "demo": ("DEMO", None, True),
    }
    model = args.model
    op_mode = args.mode
    demo = args.demo
    if args.preset:
        p_model, p_mode, p_demo = preset_map[args.preset]
        model = p_model
        if op_mode is None and p_mode is not None:
            op_mode = p_mode
        demo = demo or p_demo

    return launch_skydive_ui(
        model=model,
        whisper_model=args.stt,
        port=args.port,
        dry_run=args.dry_run or (op_mode == "dry_run"),
        planner_provider=args.provider,
        planner_url=args.planner_url,
        planner_model=args.planner_model,
        planner_key=args.planner_key,
        gemini_key=args.gemini_key,
        gemini_model=args.gemini_model,
        cdp_port=args.cdp_port,
        record_dir=args.record,
        use_running_server=args.running,
        demo=demo,
        operating_mode=op_mode,
    )


if __name__ == "__main__":
    raise SystemExit(main())
