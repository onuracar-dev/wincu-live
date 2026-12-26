#!/usr/bin/env python3
"""wincu-turbo CLI: DXGI live probe, local Holo-3.1-4B server, Action Chunking, Dual-System agent & benchmark."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any

from wincu import win32_core

win32_core.enable_dpi_awareness()

from wincu.turbo import action_dsl, app_notes, doctor, dxgi_capture, instant_commands, live_dom_uia, router, telemetry, vlm_client

ROOT = Path(__file__).resolve().parent
DEFAULT_SERVER_EXE = ROOT / "runtime" / "llama-vulkan" / "llama-server.exe"
DEFAULT_MODEL = ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.Q4_K_M.gguf"
DEFAULT_MMPROJ = ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.mmproj-Q8_0.gguf"


def _cmd_probe(args: argparse.Namespace) -> int:
    """Live benchmark of DXGI capture ms, DirtyRect diff, UIA cache, and CDP on interactive desktop."""
    cdp = live_dom_uia.CDPClient(port=args.cdp_port)
    uia = live_dom_uia.LiveUIACache()

    with dxgi_capture.TurboScreenStream(prefer_dxgi=not args.no_dxgi) as stream:
        timings: list[float] = []
        last_pkt = None
        for _ in range(args.frames):
            pkt = stream.grab(timeout_ms=16)
            timings.append(pkt.capture_ms)
            last_pkt = pkt

        snap = uia.get_snapshot(force_refresh=True, cdp=cdp)
        snap_cached = uia.get_snapshot(force_refresh=False, cdp=cdp)

        enc_stats = {}
        if last_pkt is not None:
            pil_img, _ = last_pkt.crop_image(None)
            for w, h in [(640, 360), (960, 540), (1280, 720)]:
                _, meta = dxgi_capture.encode_image_b64(pil_img, target_width=w, target_height=h, jpeg_quality=80)
                enc_stats[f"{w}x{h}"] = {"encode_ms": meta["encode_ms"], "kb": round(meta["bytes"] / 1024.0, 1)}

    cdp.close()
    timings_sorted = sorted(timings)
    med = timings_sorted[len(timings_sorted) // 2] if timings_sorted else 0.0
    out = {
        "ok": True,
        "capture_backend": last_pkt.backend if last_pkt else "none",
        "dxgi_fallback_reason": stream.dxgi_fallback_reason,
        "screen_size": [last_pkt.width, last_pkt.height] if last_pkt else None,
        "capture_ms": {
            "median": round(med, 3),
            "min": round(min(timings), 3) if timings else 0.0,
            "max": round(max(timings), 3) if timings else 0.0,
            "samples": len(timings),
        },
        "encode_ram_jpeg": enc_stats,
        "phase1_snapshot": {
            "route": snap["route"],
            "reason": snap.get("reason"),
            "window": (snap.get("window") or {}).get("title"),
            "process": (snap.get("window") or {}).get("process"),
            "elements": snap.get("count", 0),
            "cold_ms": snap.get("elapsed_ms"),
            "cached_ms": snap_cached.get("elapsed_ms"),
        },
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _cmd_server(args: argparse.Namespace) -> int:
    """Start local llama-server Vulkan on RX 6700 XT for Holo-3.1-4B."""
    mgr = vlm_client.LlamaServerManager(
        server_exe=Path(args.server_exe),
        model_path=Path(args.model),
        mmproj_path=Path(args.mmproj) if args.mmproj else None,
        port=args.port,
        ctx_size=args.ctx,
        gpu_layers=args.ngl,
    )
    log_path = ROOT / ".cu_state" / "llama_server.log"
    print(f"Starting llama-server Vulkan on http://127.0.0.1:{args.port}/v1 ...", flush=True)
    mgr.start(log_path=log_path)
    print(f"READY! Log: {log_path}. Press Ctrl+C to stop.", flush=True)
    try:
        while mgr.proc and mgr.proc.poll() is None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopping llama-server...", flush=True)
    finally:
        mgr.stop()
    return 0


def _cmd_chunk(args: argparse.Namespace) -> int:
    """Execute a compact DSL Action Chunk directly (e.g. 'L 500 500; W 400; T selam')."""
    ops = action_dsl.parse_actions(args.dsl, coord_mode=args.coord_mode)
    vs = win32_core.get_virtual_screen()
    mons = win32_core.get_monitors()
    rect = mons[0]["rect"] if mons else vs

    stream = None if args.dry_run else dxgi_capture.TurboScreenStream(prefer_dxgi=True)
    cdp = live_dom_uia.CDPClient(port=args.cdp_port)
    exe = action_dsl.ActionChunkExecutor(stream=stream, cdp=cdp)
    try:
        res = exe.execute_chunk(ops, screen_rect=rect, dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    finally:
        exe.close()
        cdp.close()
        if stream is not None:
            stream.close()


def _cmd_run(args: argparse.Namespace) -> int:
    """Run live Dual-System Router (System-1 Reflex + optional Async System-2 Planner)."""
    reflex = vlm_client.VLMClient(base_url=args.url, model=args.model, api_key=args.api_key)
    planner = (
        vlm_client.VLMClient(base_url=args.planner_url, model=args.planner_model, api_key=args.planner_key)
        if args.planner_url
        else None
    )
    cfg = router.RouterConfig(
        mode=args.mode,
        visual_width=args.width,
        visual_height=args.height,
        jpeg_quality=args.quality,
        use_roi_on_dirty=args.roi,
        max_reflex_tokens=args.max_tokens,
        enable_thinking=args.think,
        max_steps=args.max_steps,
        dry_run=args.dry_run,
        record_dir=Path(args.record) if args.record else None,
    )
    rt = router.DualSystemRouter(reflex_client=reflex, planner_client=planner, config=cfg, cdp_port=args.cdp_port)
    try:
        trace = rt.run(args.goal)
        print(json.dumps({"ok": True, "steps": len(trace), "trace": trace}, ensure_ascii=False, indent=2))
        return 0
    finally:
        rt.close()
        reflex.close()
        if planner is not None:
            planner.close()


def _cmd_bench(args: argparse.Namespace) -> int:
    import bench_holo

    return bench_holo.run_benchmark(
        port=args.port,
        use_running_server=args.running,
        repeat=args.repeat,
    )


def _cmd_doctor(args: argparse.Namespace) -> int:
    rep = doctor.run_doctor(ping=args.ping, probe_capture=not args.no_capture)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(doctor.format_doctor_report(rep))
    return 0 if rep["ok"] else 1


def _cmd_replay(args: argparse.Namespace) -> int:
    print(telemetry.format_replay_table(limit=args.limit))
    return 0


def _cmd_notes(args: argparse.Namespace) -> int:
    if args.action == "add":
        if not args.app or not args.text:
            print("Usage: turbo.cmd notes add <AppName> <Note text>")
            return 2
        res = app_notes.add_app_note(args.app, args.text)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.action == "remove":
        if not args.app:
            print("Usage: turbo.cmd notes remove <AppName>")
            return 2
        res = app_notes.remove_app_note(args.app)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(app_notes.load_app_notes(), ensure_ascii=False, indent=2))
    return 0


def _cmd_instant(args: argparse.Namespace) -> int:
    eng = instant_commands.InstantCommandEngine()
    hit = eng.match(args.text)
    if hit is None:
        print(json.dumps({"ok": False, "matched": False, "text": args.text}, ensure_ascii=False))
        return 1
    vs = win32_core.get_virtual_screen()
    mons = win32_core.get_monitors()
    rect = mons[0]["rect"] if mons else vs
    exe = action_dsl.ActionChunkExecutor()
    try:
        res = exe.execute_chunk(hit.ops, screen_rect=rect, dry_run=args.dry_run)
        print(json.dumps({"ok": True, "matched": True, "intent": hit.intent, "reply": hit.reply, "result": res}, ensure_ascii=False, indent=2))
        return 0
    finally:
        exe.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="turbo", description="wincu-turbo: Sub-200ms Hybrid Windows Computer-Use Engine")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_probe = sub.add_parser("probe", help="Benchmark DXGI capture, JPEG RAM encode, UIA cache, and CDP on desktop")
    p_probe.add_argument("--frames", type=int, default=20)
    p_probe.add_argument("--no-dxgi", action="store_true")
    p_probe.add_argument("--cdp-port", type=int, default=9222)
    p_probe.set_defaults(func=_cmd_probe)

    p_srv = sub.add_parser("server", help="Start local llama.cpp Vulkan server with Holo-3.1-4B on RX 6700 XT")
    p_srv.add_argument("--server-exe", default=str(DEFAULT_SERVER_EXE))
    p_srv.add_argument("--model", default=str(DEFAULT_MODEL))
    p_srv.add_argument("--mmproj", default=str(DEFAULT_MMPROJ))
    p_srv.add_argument("--port", type=int, default=8081)
    p_srv.add_argument("--ctx", type=int, default=4096)
    p_srv.add_argument("--ngl", type=int, default=99)
    p_srv.set_defaults(func=_cmd_server)

    p_ch = sub.add_parser("chunk", help="Execute a compact Action DSL chunk")
    p_ch.add_argument("dsl", type=str, help="e.g. 'L 500 500; W 400; TE hello'")
    p_ch.add_argument("--coord-mode", choices=["norm1000", "pixel"], default="norm1000")
    p_ch.add_argument("--cdp-port", type=int, default=9222)
    p_ch.add_argument("--dry-run", action="store_true")
    p_ch.set_defaults(func=_cmd_chunk)

    p_run = sub.add_parser("run", help="Run live Dual-System agent loop")
    p_run.add_argument("goal", type=str)
    p_run.add_argument("--mode", choices=["hybrid", "fast", "visual"], default="hybrid")
    p_run.add_argument("--url", default="http://127.0.0.1:8081/v1")
    p_run.add_argument("--model", default="holo-3.1-4b")
    p_run.add_argument("--api-key", default="local")
    p_run.add_argument("--planner-url", default=None)
    p_run.add_argument("--planner-model", default="gpt-4o-mini")
    p_run.add_argument("--planner-key", default="local")
    p_run.add_argument("--width", type=int, default=960)
    p_run.add_argument("--height", type=int, default=540)
    p_run.add_argument("--quality", type=int, default=80)
    p_run.add_argument("--roi", action="store_true")
    p_run.add_argument("--max-tokens", type=int, default=32)
    p_run.add_argument("--think", action="store_true")
    p_run.add_argument("--max-steps", type=int, default=15)
    p_run.add_argument("--cdp-port", type=int, default=9222)
    p_run.add_argument("--dry-run", action="store_true")
    p_run.add_argument("--record", default=None, help="Save Colab QLoRA trajectory dataset to folder")
    p_run.set_defaults(func=_cmd_run)

    p_b = sub.add_parser("bench", help="Run full Holo-3.1-4B RX 6700 XT latency + grounding benchmark")
    p_b.add_argument("--port", type=int, default=8081)
    p_b.add_argument("--running", action="store_true", help="Use already-running llama-server")
    p_b.add_argument("--repeat", type=int, default=2, help="Timed iterations per configuration")
    p_b.set_defaults(func=_cmd_bench)

    p_doc = sub.add_parser("doctor", help="Check Windows DPI, DXGI, WASAPI mic, local 0.8B GPU sniper, Ollama & API keys")
    p_doc.add_argument("--ping", action="store_true", help="Send a short 16-token test ping to configured vision planner")
    p_doc.add_argument("--no-capture", action="store_true", help="Skip DXGI capture probe")
    p_doc.add_argument("--json", action="store_true", help="Print raw JSON output")
    p_doc.set_defaults(func=_cmd_doctor)

    p_rep = sub.add_parser("replay", help="Print 6-clock latency telemetry table (p50/p95) from .cu_state/runs.jsonl")
    p_rep.add_argument("--limit", type=int, default=25)
    p_rep.set_defaults(func=_cmd_replay)

    p_notes = sub.add_parser("notes", help="Manage per-app scoped context notes (list | add | remove)")
    p_notes.add_argument("action", choices=["list", "add", "remove"], nargs="?", default="list")
    p_notes.add_argument("app", nargs="?", default="")
    p_notes.add_argument("text", nargs="?", default="")
    p_notes.set_defaults(func=_cmd_notes)

    p_inst = sub.add_parser("instant", help="Test or run a 0-API instant desktop command (TR/EN)")
    p_inst.add_argument("text", type=str)
    p_inst.add_argument("--dry-run", action="store_true")
    p_inst.set_defaults(func=_cmd_instant)

    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
