#!/usr/bin/env python3
"""Launcher for wincu-turbo Skydive-style Floating Kinetic Dots + Voice UI."""

from __future__ import annotations

import argparse
import sys

from wincu import win32_core

win32_core.enable_dpi_awareness()

from wincu.turbo.skydive_ui import launch_skydive_ui


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="wincu-turbo Skydive Floating Dots + Voice Interface")
    ap.add_argument("--model", choices=["G-LIVE", "HAIKU", "LUNA", "0.8B", "4B"], default="G-LIVE", help="Starting mode: G-LIVE (Gemini Live bidirectional audio+video), HAIKU, LUNA, 0.8B, 4B")
    ap.add_argument("--stt", choices=["tiny", "base", "small", "medium"], default="base", help="Local faster-whisper STT model (used only outside G-LIVE)")
    ap.add_argument("--port", type=int, default=8081, help="Local llama-server port")
    ap.add_argument("--running", action="store_true", help="Attach to already-running llama-server on --port")
    ap.add_argument("--dry-run", action="store_true", help="Start in safe preview mode (draws target rings without clicking)")
    ap.add_argument("--cdp-port", type=int, default=9222, help="Chrome DevTools Protocol port for zero-pixel DOM")
    ap.add_argument("--planner-url", default=None, help="OpenCode Go / OpenAI-compatible planner base URL")
    ap.add_argument("--planner-model", default=None, help="OpenCode model ID")
    ap.add_argument("--planner-key", default=None, help="OpenCode API key")
    ap.add_argument("--gemini-key", default=None, help="Gemini API key (default: GEMINI_API_KEY or .cu_state/gemini.env)")
    ap.add_argument("--gemini-model", default=None, help="Gemini Live model ID (default: auto-discover newest Live model)")
    ap.add_argument("--record", default=None, help="Optional folder to record Colab QLoRA trajectories")
    args = ap.parse_args(argv)

    return launch_skydive_ui(
        model=args.model,
        whisper_model=args.stt,
        port=args.port,
        dry_run=args.dry_run,
        planner_url=args.planner_url,
        planner_model=args.planner_model,
        planner_key=args.planner_key,
        gemini_key=args.gemini_key,
        gemini_model=args.gemini_model,
        cdp_port=args.cdp_port,
        record_dir=args.record,
        use_running_server=args.running,
    )


if __name__ == "__main__":
    raise SystemExit(main())
