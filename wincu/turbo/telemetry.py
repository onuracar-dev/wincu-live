"""Six-Clock Structured JSONL Telemetry + Replay Table Formatter (capture / redact / infer / safety / dispatch / total)."""

from __future__ import annotations

import json
from pathlib import Path
import statistics
import time
from typing import Any

from . import secret_store

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_RUNS_LOG = ROOT / ".cu_state" / "runs.jsonl"


def record_event(
    *,
    route: str,
    action: str,
    ok: bool,
    mode: str = "drive",
    model: str = "",
    capture_ms: float = 0.0,
    redact_ms: float = 0.0,
    infer_ms: float = 0.0,
    safety_ms: float = 0.0,
    dispatch_ms: float = 0.0,
    total_ms: float = 0.0,
    note: str = "",
    path: Path = DEFAULT_RUNS_LOG,
) -> dict[str, Any]:
    """Append one scrubbed 6-clock timing record to .cu_state/runs.jsonl."""
    entry = {
        "ts": round(time.time(), 3),
        "time": time.strftime("%H:%M:%S"),
        "route": route,
        "mode": mode,
        "model": model,
        "action": secret_store.scrub_secrets(action)[:64],
        "ok": bool(ok),
        "capture_ms": round(float(capture_ms), 2),
        "redact_ms": round(float(redact_ms), 2),
        "infer_ms": round(float(infer_ms), 2),
        "safety_ms": round(float(safety_ms), 2),
        "dispatch_ms": round(float(dispatch_ms), 2),
        "total_ms": round(float(total_ms), 2),
        "note": secret_store.scrub_secrets(note)[:120],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return entry


def load_events(limit: int = 50, path: Path = DEFAULT_RUNS_LOG) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for raw in lines[-max(1, limit) :]:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    out.append(obj)
            except Exception:
                continue
    except Exception:
        return []
    return out


def format_replay_table(limit: int = 25, path: Path = DEFAULT_RUNS_LOG) -> str:
    """Format recent 6-clock telemetry runs into a clean monospace table + p50/p95 summary."""
    events = load_events(limit=limit, path=path)
    if not events:
        return f"No telemetry events found yet ({path}). Run skydive.cmd or turbo.cmd first."

    lines = [
        f"{'TIME':<8} {'ROUTE':<13} {'ACTION':<22} {'CAP':>6} {'RED':>5} {'INF':>7} {'DISP':>6} {'TOT':>7} {'OK':>3}",
        "-" * 86,
    ]
    totals: list[float] = []
    instant_totals: list[float] = []
    for e in events:
        tot = float(e.get("total_ms", 0.0))
        totals.append(tot)
        if str(e.get("route", "")).startswith("instant"):
            instant_totals.append(tot)
        lines.append(
            f"{str(e.get('time', '')):<8} "
            f"{str(e.get('route', ''))[:13]:<13} "
            f"{str(e.get('action', ''))[:22]:<22} "
            f"{float(e.get('capture_ms', 0)):>6.1f} "
            f"{float(e.get('redact_ms', 0)):>5.1f} "
            f"{float(e.get('infer_ms', 0)):>7.1f} "
            f"{float(e.get('dispatch_ms', 0)):>6.1f} "
            f"{tot:>7.1f} "
            f"{'OK' if e.get('ok') else 'ERR':>3}"
        )
    lines.append("-" * 86)
    p50 = statistics.median(totals)
    s_tot = sorted(totals)
    p95 = s_tot[min(len(s_tot) - 1, int(len(s_tot) * 0.95))]
    summary = f"Events: {len(events)} | Total p50={p50:.1f}ms, p95={p95:.1f}ms"
    if instant_totals:
        summary += f" | 0-API Instant p50={statistics.median(instant_totals):.1f}ms ({len(instant_totals)} runs)"
    lines.append(summary)
    return "\n".join(lines)
