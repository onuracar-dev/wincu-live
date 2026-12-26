"""Compact 4-Token Action DSL + JSON Tool-Call Parser + Multi-Step Action Chunking Executor."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import time
from typing import Any

from .. import state, win32_core
from . import dxgi_capture, fast_input, live_dom_uia

DSL_SYSTEM_PROMPT = (
    "You are a fast Windows computer-use reflex controller. Output ONLY compact action lines, no explanations.\n"
    "Coordinates are normalized 0..999 relative to the image (x=0 left..999 right, y=0 top..999 bottom).\n"
    "Valid commands (one per line, you may emit a short chunk of 1-5 actions):\n"
    "  L x y          (left click)\n"
    "  R x y          (right click)\n"
    "  D x y          (double click)\n"
    "  I id           (click UIA/DOM element id)\n"
    "  M dx dy        (relative 3D camera mouse move in px)\n"
    "  H key ms       (hold key for ms, e.g. H w 300)\n"
    "  P key          (press single key, e.g. P enter)\n"
    "  K ctrl+s       (hotkey)\n"
    "  T text         (type text)\n"
    "  TE text        (type text and press Enter)\n"
    "  S amount       (scroll, positive up / negative down)\n"
    "  W ms           (wait for screen change up to ms)\n"
    "  N              (no-op / wait)\n"
    "  DONE           (task complete)"
)


@dataclass
class ActionOp:
    op: str  # L, R, D, MID, I, DRAG, M, H, HA, P, K, T, TE, S, W, N, DONE
    args: dict[str, Any] = field(default_factory=dict)
    raw: str = ""
    coord_mode: str = "norm1000"  # "norm1000" or "pixel"


_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\s*(.*?)```", re.DOTALL)
_FUNC_CLICK_RE = re.compile(
    r"(click|left_click|right_click|double_click|move|mouse_move)\s*\(\s*(?:x\s*=\s*)?(-?\d+(?:\.\d+)?)\s*,\s*(?:y\s*=\s*)?(-?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> blocks or unclosed thinking preambles if any."""
    cleaned = _THINK_RE.sub("", text).strip()
    if "</think>" in cleaned:
        cleaned = cleaned.split("</think>", 1)[1].strip()
    return cleaned


def _parse_json_actions(text: str, default_coord_mode: str) -> list[ActionOp]:
    """Parse standard Holo-3.1 / OpenAI / Qwen JSON action payloads into ActionOp list."""
    ops: list[ActionOp] = []
    # Try whole text or fenced JSON or embedded {...}
    candidates = [text]
    for m in _FENCE_RE.finditer(text):
        candidates.insert(0, m.group(1).strip())
    brace_start = text.find("{")
    brace_end = text.rfind("}")
    if brace_start != -1 and brace_end > brace_start:
        candidates.append(text[brace_start : brace_end + 1])

    parsed: Any = None
    for cand in candidates:
        try:
            parsed = json.loads(cand)
            break
        except Exception:
            continue
    if parsed is None:
        return ops

    items = parsed if isinstance(parsed, list) else (parsed.get("actions") if isinstance(parsed, dict) and isinstance(parsed.get("actions"), list) else [parsed])
    for obj in items:
        if not isinstance(obj, dict):
            continue
        # Unwrap {"name": "...", "arguments": {...}}
        if "arguments" in obj and isinstance(obj["arguments"], dict):
            name = str(obj.get("name", "")).lower()
            a = obj["arguments"]
        else:
            name = str(obj.get("action") or obj.get("type") or obj.get("tool") or "").lower()
            a = obj

        # Handle coordinate list [x, y] or separate x, y
        x = a.get("x")
        y = a.get("y")
        coord = a.get("coordinate") or a.get("coordinates") or a.get("point")
        if (x is None or y is None) and isinstance(coord, (list, tuple)) and len(coord) >= 2:
            x, y = coord[0], coord[1]

        cm = str(a.get("coord_mode", default_coord_mode))
        if name in ("click", "left_click", "tap", "click_at") and x is not None and y is not None:
            btn = str(a.get("button", "left")).lower()
            op_code = "R" if btn == "right" else ("MID" if btn == "middle" else "L")
            ops.append(ActionOp(op_code, {"x": float(x), "y": float(y)}, raw=json.dumps(obj), coord_mode=cm))
        elif name in ("right_click", "rightclick") and x is not None and y is not None:
            ops.append(ActionOp("R", {"x": float(x), "y": float(y)}, raw=json.dumps(obj), coord_mode=cm))
        elif name in ("double_click", "doubleclick") and x is not None and y is not None:
            ops.append(ActionOp("D", {"x": float(x), "y": float(y)}, raw=json.dumps(obj), coord_mode=cm))
        elif name in ("move", "hover", "mouse_move") and x is not None and y is not None:
            ops.append(ActionOp("MOVE", {"x": float(x), "y": float(y)}, raw=json.dumps(obj), coord_mode=cm))
        elif name in ("click_id", "element_click") and a.get("id") is not None:
            ops.append(ActionOp("I", {"id": int(a["id"])}, raw=json.dumps(obj)))
        elif name in ("type", "write", "input_text") and a.get("text") is not None:
            op_code = "TE" if a.get("enter") else "T"
            ops.append(ActionOp(op_code, {"text": str(a["text"])}, raw=json.dumps(obj)))
        elif name in ("press", "key", "press_key") and a.get("key") is not None:
            k_str = str(a["key"]).strip()
            # Auto-upgrade combo strings like "ctrl+z" emitted via press_key into a proper hotkey op
            if "+" in k_str and k_str != "+":
                ops.append(ActionOp("K", {"combo": k_str}, raw=json.dumps(obj)))
            else:
                ops.append(
                    ActionOp(
                        "P",
                        {"key": k_str, "count": max(1, int(a.get("count", 1)))},
                        raw=json.dumps(obj),
                    )
                )
        elif name == "hotkey" and (a.get("keys") or a.get("combo")):
            ks = a.get("keys") or a.get("combo")
            combo = "+".join(ks) if isinstance(ks, list) else str(ks)
            ops.append(ActionOp("K", {"combo": combo}, raw=json.dumps(obj)))
        elif name in ("scroll", "wheel"):
            ops.append(ActionOp("S", {"amount": int(a.get("amount", a.get("delta", -300)))}, raw=json.dumps(obj)))
        elif name in ("relative_move", "camera_move") and (a.get("dx") is not None or a.get("dy") is not None):
            ops.append(ActionOp("M", {"dx": int(a.get("dx", 0)), "dy": int(a.get("dy", 0)), "steps": int(a.get("steps", 1))}, raw=json.dumps(obj)))
        elif name in ("hold", "key_hold") and a.get("key") is not None:
            ops.append(ActionOp("H", {"key": str(a["key"]), "ms": int(a.get("ms", a.get("duration_ms", 200)))}, raw=json.dumps(obj)))
        elif name in ("open_app", "launch", "start_app") and (a.get("name") or a.get("app")):
            ops.append(ActionOp("OPEN", {"name": str(a.get("name") or a.get("app"))}, raw=json.dumps(obj)))
        elif name in ("open_url", "goto", "navigate") and a.get("url"):
            ops.append(ActionOp("URL", {"url": str(a["url"])}, raw=json.dumps(obj)))
        elif name in ("close_window", "close_app", "close") and (a.get("target") or a.get("window") or a.get("app")):
            ops.append(
                ActionOp(
                    "CLOSE_WIN",
                    {
                        "target": str(a.get("target") or a.get("window") or a.get("app")),
                        "force": bool(a.get("force", False)),
                    },
                    raw=json.dumps(obj),
                )
            )
        elif name in ("focus_window", "switch_window", "focus") and (a.get("target") or a.get("window")):
            ops.append(ActionOp("FOCUS_WIN", {"target": str(a.get("target") or a.get("window"))}, raw=json.dumps(obj)))
        elif name in ("minimize_window", "minimize") and (a.get("target") or a.get("window")):
            ops.append(ActionOp("MIN_WIN", {"target": str(a.get("target") or a.get("window"))}, raw=json.dumps(obj)))
        elif name in ("maximize_window", "maximize") and (a.get("target") or a.get("window")):
            ops.append(ActionOp("MAX_WIN", {"target": str(a.get("target") or a.get("window"))}, raw=json.dumps(obj)))
        elif name in ("visual_click", "vclick", "find_click", "smart_click") and a.get("target"):
            ops.append(
                ActionOp(
                    "SMART_CLICK" if name == "smart_click" else "VCLICK",
                    {
                        "target": str(a["target"]),
                        "button": str(a.get("button", "left")),
                        "clicks": int(a.get("clicks", 1)),
                        "high_res": bool(a.get("high_res", False)),
                    },
                    raw=json.dumps(obj),
                )
            )
        elif name in ("say", "reply", "message", "notify") and (a.get("text") or a.get("message")):
            ops.append(ActionOp("SAY", {"text": str(a.get("text") or a.get("message"))}, raw=json.dumps(obj)))
        elif name in ("drag", "swipe") and (a.get("x1") is not None and a.get("y1") is not None and a.get("x2") is not None and a.get("y2") is not None):
            ops.append(
                ActionOp(
                    "DRAG",
                    {
                        "x1": float(a["x1"]),
                        "y1": float(a["y1"]),
                        "x2": float(a["x2"]),
                        "y2": float(a["y2"]),
                        "button": str(a.get("button", "left")),
                    },
                    raw=json.dumps(obj),
                    coord_mode=cm,
                )
            )
        elif name in ("draw_strokes", "draw", "strokes") and isinstance(a.get("strokes"), list):
            ops.append(
                ActionOp(
                    "DRAW",
                    {"strokes": a["strokes"], "button": str(a.get("button", "left"))},
                    raw=json.dumps(obj),
                    coord_mode=cm,
                )
            )
        elif name in ("quit_self", "exit_self", "close_self"):
            ops.append(ActionOp("QUIT_SELF", {}, raw=json.dumps(obj)))
        elif name in ("wait_window", "wait_for_window") and (a.get("target") or a.get("window")):
            ops.append(
                ActionOp(
                    "WAIT_WIN",
                    {"target": str(a.get("target") or a.get("window")), "timeout_sec": float(a.get("timeout_sec", 12.0))},
                    raw=json.dumps(obj),
                )
            )
        elif name in ("wait", "wait_dirty", "wait_ready"):
            ops.append(ActionOp("W", {"ms": int(a.get("ms", 400))}, raw=json.dumps(obj)))
        elif name in ("done", "finish", "complete"):
            say_txt = str(a.get("say") or a.get("text") or a.get("message") or "").strip()
            if say_txt:
                ops.append(ActionOp("SAY", {"text": say_txt}, raw=json.dumps(obj)))
            ops.append(ActionOp("DONE", {}, raw=json.dumps(obj)))
        elif x is not None and y is not None and not name:
            ops.append(ActionOp("L", {"x": float(x), "y": float(y)}, raw=json.dumps(obj), coord_mode=cm))
    return ops


def parse_actions(raw_output: str, coord_mode: str = "norm1000") -> list[ActionOp]:
    """Parse either Compact 4-Token DSL lines, JSON actions, or click(x, y) function calls."""
    text = strip_thinking(raw_output)
    if not text:
        return []

    # 1. Try JSON first if output clearly looks like JSON
    if "{" in text and "}" in text:
        json_ops = _parse_json_actions(text, default_coord_mode=coord_mode)
        if json_ops:
            return json_ops

    # Unwrap code fence if present
    m_fence = _FENCE_RE.search(text)
    if m_fence:
        text = m_fence.group(1).strip()

    # 2. Parse compact DSL lines (also allow ';' chunking on single line)
    ops: list[ActionOp] = []
    raw_lines: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ";" in line and not line.upper().startswith(("T ", "TE ")):
            raw_lines.extend(part.strip() for part in line.split(";") if part.strip())
        else:
            raw_lines.append(line)

    for line in raw_lines:
        parts = line.split()
        if not parts:
            continue
        cmd = parts[0].upper()
        try:
            if cmd in ("L", "R", "D", "MID") and len(parts) >= 3:
                x_s = parts[1].rstrip(",")
                y_s = parts[2].rstrip(",")
                ops.append(ActionOp(cmd, {"x": float(x_s), "y": float(y_s)}, raw=line, coord_mode=coord_mode))
            elif cmd == "I" and len(parts) >= 2:
                ops.append(ActionOp("I", {"id": int(parts[1].lstrip("#"))}, raw=line))
            elif cmd == "DRAG" and len(parts) >= 5:
                btn = parts[5].lower() if len(parts) >= 6 else "left"
                ops.append(
                    ActionOp(
                        "DRAG",
                        {
                            "x1": float(parts[1]),
                            "y1": float(parts[2]),
                            "x2": float(parts[3]),
                            "y2": float(parts[4]),
                            "button": btn,
                        },
                        raw=line,
                        coord_mode=coord_mode,
                    )
                )
            elif cmd == "M" and len(parts) >= 3:
                steps = int(parts[3]) if len(parts) >= 4 else 1
                ops.append(ActionOp("M", {"dx": int(float(parts[1])), "dy": int(float(parts[2])), "steps": steps}, raw=line))
            elif cmd in ("H", "HA") and len(parts) >= 2:
                ms = int(float(parts[2])) if len(parts) >= 3 else 200
                ops.append(ActionOp(cmd, {"key": parts[1], "ms": ms}, raw=line))
            elif cmd == "P" and len(parts) >= 2:
                cnt = int(parts[2]) if len(parts) >= 3 else 1
                ops.append(ActionOp("P", {"key": parts[1], "count": cnt}, raw=line))
            elif cmd == "K" and len(parts) >= 2:
                ops.append(ActionOp("K", {"combo": "+".join(parts[1:])}, raw=line))
            elif cmd in ("T", "TE"):
                payload = line[len(parts[0]) :].strip()
                if len(payload) >= 2 and payload[0] == payload[-1] and payload[0] in ('"', "'"):
                    payload = payload[1:-1]
                ops.append(ActionOp(cmd, {"text": payload}, raw=line))
            elif cmd == "S" and len(parts) >= 2:
                ops.append(ActionOp("S", {"amount": int(float(parts[1]))}, raw=line))
            elif cmd == "W":
                ms = int(float(parts[1])) if len(parts) >= 2 else 400
                ops.append(ActionOp("W", {"ms": ms}, raw=line))
            elif cmd in ("N", "NOOP"):
                ops.append(ActionOp("N", {}, raw=line))
            elif cmd == "DONE":
                ops.append(ActionOp("DONE", {}, raw=line))
        except Exception:
            continue

    if ops:
        return ops

    # 3. Fallback regex for click(x, y) / coordinate pairs
    for m in _FUNC_CLICK_RE.finditer(text):
        fn = m.group(1).lower()
        x, y = float(m.group(2)), float(m.group(3))
        op_code = "R" if "right" in fn else ("D" if "double" in fn else "L")
        ops.append(ActionOp(op_code, {"x": x, "y": y}, raw=m.group(0), coord_mode=coord_mode))
    return ops


def map_coords_to_screen(
    x: float,
    y: float,
    screen_rect: dict[str, int],
    coord_mode: str = "norm1000",
) -> tuple[int, int]:
    """Map normalized 0..999 (or 0..1) or raw ROI pixel coords back to physical absolute screen pixels."""
    ox = int(screen_rect["x"])
    oy = int(screen_rect["y"])
    w = max(1, int(screen_rect["width"]))
    h = max(1, int(screen_rect["height"]))

    if coord_mode == "pixel":
        return ox + int(round(x)), oy + int(round(y))
    if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and (x < 1.0 or y < 1.0):
        return ox + int(round(x * (w - 1))), oy + int(round(y * (h - 1)))
    # Standard 0..999 (Qwen-VL / Holo-3.1 convention)
    nx = max(0.0, min(999.0, float(x))) / 999.0
    ny = max(0.0, min(999.0, float(y))) / 999.0
    return ox + int(round(nx * (w - 1))), oy + int(round(ny * (h - 1)))


class ActionChunkExecutor:
    """Executes multi-step action chunks back-to-back with DXGI wait_dirty and sub-ms Win32 input."""

    def __init__(
        self,
        stream: dxgi_capture.TurboScreenStream | None = None,
        cdp: live_dom_uia.CDPClient | None = None,
        uia_cache: live_dom_uia.LiveUIACache | None = None,
    ) -> None:
        self.stream = stream
        self.cdp = cdp
        self.uia_cache = uia_cache
        self.hold_mgr = fast_input.AsyncKeyHoldManager()

    def execute_chunk(
        self,
        ops: list[ActionOp],
        screen_rect: dict[str, int],
        elements: list[dict[str, Any]] | None = None,
        abort_on_window_change: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        t_start = time.perf_counter()
        results: list[dict[str, Any]] = []
        initial_fg = int(win32_core.user32.GetForegroundWindow() or 0) if not dry_run else 0
        elem_by_id = {int(e["id"]): e for e in (elements or [])}
        done_flag = False

        for idx, op in enumerate(ops):
            t0 = time.perf_counter()
            if not dry_run and abort_on_window_change and idx > 0 and initial_fg:
                cur_fg = int(win32_core.user32.GetForegroundWindow() or 0)
                if cur_fg and cur_fg != initial_fg:
                    results.append({"index": idx, "op": op.op, "aborted": True, "reason": "foreground_window_changed"})
                    break

            if op.op == "DONE":
                done_flag = True
                results.append({"index": idx, "op": "DONE", "ms": 0.0})
                break

            if op.op == "N":
                results.append({"index": idx, "op": "N", "ms": 0.0})
                continue

            if dry_run:
                res: dict[str, Any] = {"dry_run": True, "args": dict(op.args)}
                if op.op in ("L", "R", "D", "MID"):
                    sx, sy = map_coords_to_screen(op.args["x"], op.args["y"], screen_rect, op.coord_mode)
                    res["screen_xy"] = [sx, sy]
                results.append({"index": idx, "op": op.op, **res, "ms": round((time.perf_counter() - t0) * 1000.0, 3)})
                continue

            if op.op in ("L", "R", "D", "MID"):
                sx, sy = map_coords_to_screen(op.args["x"], op.args["y"], screen_rect, op.coord_mode)
                btn = "right" if op.op == "R" else ("middle" if op.op == "MID" else "left")
                clicks = 2 if op.op == "D" else 1
                res = fast_input.fast_click(sx, sy, button=btn, clicks=clicks)
            elif op.op == "MOVE":
                sx, sy = map_coords_to_screen(op.args["x"], op.args["y"], screen_rect, op.coord_mode)
                res = fast_input.fast_move(sx, sy)
            elif op.op == "I":
                eid = int(op.args["id"])
                el = elem_by_id.get(eid)
                if el is None:
                    cache = state.load_elements_cache() or {}
                    el = next((e for e in cache.get("elements", []) if int(e["id"]) == eid), None)
                if el is None:
                    results.append({"index": idx, "op": "I", "ok": False, "error": f"element_id_{eid}_not_found"})
                    break
                if el.get("source") == "cdp" and self.cdp is not None and self.cdp.click_id(eid):
                    res = {"id": eid, "via": "cdp_direct", "name": el.get("name")}
                else:
                    cx, cy = el["center"]
                    res = fast_input.fast_click(int(cx), int(cy), button="left", clicks=1)
                    res["id"] = eid
                    res["via"] = "win32_sendinput"
            elif op.op == "M":
                res = fast_input.relative_move(op.args["dx"], op.args["dy"], steps=op.args.get("steps", 1))
            elif op.op == "H":
                res = fast_input.key_hold(op.args["key"], duration_ms=op.args.get("ms", 200))
            elif op.op == "HA":
                res = self.hold_mgr.hold(op.args["key"], duration_ms=op.args.get("ms", 250))
            elif op.op == "P":
                res = fast_input.fast_key_tap(op.args["key"], count=op.args.get("count", 1))
            elif op.op == "K":
                res = fast_input.fast_hotkey([op.args["combo"]])
            elif op.op in ("T", "TE"):
                res = fast_input.fast_type(op.args["text"], enter=(op.op == "TE"))
            elif op.op == "S":
                res = fast_input.fast_scroll(op.args["amount"])
            elif op.op == "W":
                ms = int(op.args.get("ms", 400))
                if self.stream is not None:
                    wres = self.stream.wait_for_dirty(timeout_ms=ms)
                    res = {
                        "changed": wres["changed"],
                        "elapsed_ms": wres["elapsed_ms"],
                        "dirty_count": wres["dirty_count"],
                        "backend": wres["backend"],
                    }
                else:
                    time.sleep(min(ms, 2000) / 1000.0)
                    res = {"changed": None, "elapsed_ms": ms, "backend": "sleep_fallback"}
            elif op.op == "OPEN":
                import glob
                import os
                from pathlib import Path
                import shutil
                import subprocess

                app_name = str(op.args.get("name", "")).strip()
                # Strip trailing version numbers (e.g. "Blender 3.3" -> "blender") so OCR misreads still launch!
                base_name = re.sub(r"\s+\d+(?:\.\d+)*$", "", app_name).strip() or app_name
                low = base_name.lower()

                direct_bins: dict[str, list[str]] = {
                    "chrome": ["chrome.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe"],
                    "google chrome": ["chrome.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe"],
                    "notepad": ["notepad.exe"],
                    "not defteri": ["notepad.exe"],
                    "calc": ["calc.exe"],
                    "hesap makinesi": ["calc.exe"],
                    "explorer": ["explorer.exe"],
                    "dosya gezgini": ["explorer.exe"],
                    "cmd": ["cmd.exe"],
                    "powershell": ["powershell.exe"],
                    "taskmgr": ["taskmgr.exe"],
                    "task manager": ["taskmgr.exe"],
                    "code": ["code.cmd", "code", str(Path.home() / r"AppData\Local\Programs\Microsoft VS Code\Code.exe")],
                    "vscode": ["code.cmd", "code", str(Path.home() / r"AppData\Local\Programs\Microsoft VS Code\Code.exe")],
                    "visual studio code": ["code.cmd", "code", str(Path.home() / r"AppData\Local\Programs\Microsoft VS Code\Code.exe")],
                    "steam": [r"C:\Program Files (x86)\Steam\steam.exe"],
                    "blender": sorted(glob.glob(r"C:\Program Files\Blender Foundation\Blender*\blender.exe"), reverse=True),
                }
                launched = False
                for cand in direct_bins.get(low, []):
                    if os.path.exists(cand) or shutil.which(cand):
                        subprocess.Popen([cand], shell=False)
                        launched = True
                        res = {"app": app_name, "matched": cand, "via": "direct_exec"}
                        break

                # 2. Fuzzy search Desktop & Start Menu .lnk shortcuts (instant, immune to version typos)
                if not launched and low:
                    shortcut_dirs = [
                        Path.home() / "Desktop",
                        Path(r"C:\Users\Public\Desktop"),
                        Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
                        Path(r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs"),
                    ]
                    best_lnk: Path | None = None
                    for sdir in shortcut_dirs:
                        if not sdir.exists():
                            continue
                        for lnk in sdir.rglob("*.lnk"):
                            stem = lnk.stem.lower()
                            if stem == low or low in stem:
                                best_lnk = lnk
                                break
                        if best_lnk is not None:
                            break
                    if best_lnk is not None:
                        os.startfile(str(best_lnk))
                        launched = True
                        res = {"app": app_name, "matched": best_lnk.name, "via": "shortcut_lnk"}

                # 3. Fallback: Start Menu search using clean base_name
                if not launched:
                    fast_input.fast_key_tap("win")
                    time.sleep(0.32)
                    if base_name:
                        fast_input.fast_type(base_name, enter=False)
                        time.sleep(0.28)
                        fast_input.fast_key_tap("enter")
                    res = {"app": base_name, "via": "start_menu"}
            elif op.op == "URL":
                import os

                url = str(op.args.get("url", "")).strip()
                if url and not url.startswith(("http://", "https://", "ms-settings:", "shell:", "mailto:")):
                    url = "https://" + url
                os.startfile(url)
                res = {"url": url, "via": "os_startfile"}
            elif op.op == "CLOSE_WIN":
                import ctypes
                import os
                from ctypes import wintypes

                WM_CLOSE = 0x0010
                PROCESS_TERMINATE = 0x0001
                win32_core.user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                win32_core.user32.PostMessageW.restype = wintypes.BOOL
                win32_core.kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                win32_core.kernel32.OpenProcess.restype = wintypes.HANDLE
                win32_core.kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
                win32_core.kernel32.TerminateProcess.restype = wintypes.BOOL
                win32_core.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                win32_core.kernel32.CloseHandle.restype = wintypes.BOOL

                target = str(op.args.get("target", "")).strip()
                force = bool(op.args.get("force", False))
                tl = target.lower()
                own_pids = {os.getpid(), os.getppid()}
                never_force_procs = {"explorer.exe", "dwm.exe", "csrss.exe", "winlogon.exe", "llama-server.exe"}

                def _is_protected(w: dict[str, Any]) -> bool:
                    title_l = (w.get("title") or "").lower()
                    proc_l = (w.get("process") or "").lower()
                    if int(w.get("pid") or 0) in own_pids:
                        return True
                    if "skydive turbo" in title_l or "wincu-turbo" in title_l:
                        return True
                    if force and proc_l in never_force_procs:
                        return True
                    # Protect Antigravity unless explicitly requested by name
                    if "antigravity" in proc_l and "antigravity" not in tl:
                        return True
                    return False

                candidates = [
                    w
                    for w in win32_core.list_windows(include_all=False)
                    if not _is_protected(w) and tl in f"{w['title']} {w['process']}".lower()
                ]
                if not candidates:
                    candidates = [
                        w
                        for w in win32_core.list_windows(include_all=True)
                        if not _is_protected(w) and tl in f"{w['title']} {w['process']}".lower()
                    ]
                # Prefer the main application window (largest area) over tiny restore/tooltip popups
                candidates.sort(
                    key=lambda w: int((w.get("rect") or {}).get("width", 0)) * int((w.get("rect") or {}).get("height", 0)),
                    reverse=True,
                )
                win = candidates[0] if candidates else None
                if win:
                    pid = int(win.get("pid") or 0)
                    if force and pid and pid not in own_pids:
                        h_proc = win32_core.kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
                        terminated = False
                        if h_proc:
                            try:
                                terminated = bool(win32_core.kernel32.TerminateProcess(h_proc, 0))
                            finally:
                                win32_core.kernel32.CloseHandle(h_proc)
                        if terminated:
                            res = {
                                "target": target,
                                "terminated_pid": pid,
                                "title": win["title"],
                                "process": win["process"],
                                "force": True,
                                "via": "win32_terminate_process",
                            }
                        else:
                            win32_core.user32.PostMessageW(int(win["hwnd"]), WM_CLOSE, 0, 0)
                            res = {
                                "target": target,
                                "closed_hwnd": win["hwnd"],
                                "title": win["title"],
                                "process": win["process"],
                                "force": False,
                                "via": "win32_wm_close_fallback",
                            }
                    else:
                        win32_core.user32.PostMessageW(int(win["hwnd"]), WM_CLOSE, 0, 0)
                        res = {
                            "target": target,
                            "closed_hwnd": win["hwnd"],
                            "title": win["title"],
                            "process": win["process"],
                            "force": False,
                            "via": "win32_wm_close",
                        }
                else:
                    res = {"target": target, "ok": False, "error": "window_not_found_or_protected"}
            elif op.op == "FOCUS_WIN":
                target = str(op.args.get("target", "")).strip()
                win = win32_core.find_window(target)
                if win:
                    focused = win32_core.focus_window(win["hwnd"], restore=True)
                    res = {"target": target, "focused": focused, "title": win["title"], "via": "win32_focus"}
                else:
                    res = {"target": target, "ok": False, "error": "window_not_found"}
            elif op.op in ("MIN_WIN", "MAX_WIN"):
                SW_MINIMIZE = 6
                SW_MAXIMIZE = 3
                target = str(op.args.get("target", "")).strip()
                win = win32_core.find_window(target)
                if win:
                    cmd_flag = SW_MINIMIZE if op.op == "MIN_WIN" else SW_MAXIMIZE
                    win32_core.user32.ShowWindow(int(win["hwnd"]), cmd_flag)
                    res = {"target": target, "title": win["title"], "via": "win32_showwindow", "state": "minimized" if op.op == "MIN_WIN" else "maximized"}
                else:
                    res = {"target": target, "ok": False, "error": "window_not_found"}
            elif op.op == "DRAG":
                sx1, sy1 = map_coords_to_screen(op.args["x1"], op.args["y1"], screen_rect, op.coord_mode)
                sx2, sy2 = map_coords_to_screen(op.args["x2"], op.args["y2"], screen_rect, op.coord_mode)
                res = fast_input.fast_drag(sx1, sy1, sx2, sy2, button=op.args.get("button", "left"))
            elif op.op == "DRAW":
                strokes = op.args.get("strokes") or []
                drawn = 0
                for stroke in strokes[:24]:
                    if state.is_stopped():
                        break
                    if not isinstance(stroke, list) or len(stroke) < 2:
                        continue
                    pts = [
                        map_coords_to_screen(float(p[0]), float(p[1]), screen_rect, op.coord_mode)
                        for p in stroke
                        if isinstance(p, (list, tuple)) and len(p) >= 2
                    ]
                    if len(pts) >= 2:
                        fast_input.draw_polyline(pts, button=op.args.get("button", "left"), step_ms=8.0)
                        drawn += 1
                        time.sleep(0.025)
                res = {"strokes_drawn": drawn}
            elif op.op == "WAIT_WIN":
                target = str(op.args.get("target", "")).strip()
                timeout_s = max(1.0, min(20.0, float(op.args.get("timeout_sec", 12.0))))
                deadline = time.monotonic() + timeout_s
                found_win = None
                while time.monotonic() < deadline and not state.is_stopped():
                    w = win32_core.find_window(target)
                    if w and not w.get("minimized") and w["rect"]["width"] > 100:
                        found_win = w
                        break
                    time.sleep(0.18)
                if found_win:
                    win32_core.focus_window(found_win["hwnd"])
                    proc_l = (found_win.get("process") or "").lower()
                    heavy_gpu = proc_l in ("blender.exe", "unrealeditor.exe", "unrealengine.exe", "code.exe", "photoshop.exe", "resolve.exe", "unity.exe")
                    settle = 1.35 if heavy_gpu else 0.45
                    time.sleep(settle)
                    res = {"target": target, "appeared": True, "title": found_win["title"], "process": found_win["process"], "settle_s": settle}
                else:
                    res = {"target": target, "appeared": False, "ok": False}
            elif op.op == "QUIT_SELF":
                res = {"quit_self": True}
                done_flag = True
            else:
                res = {"skipped": True}

            if self.uia_cache is not None and op.op in ("L", "R", "D", "I", "P", "K", "TE"):
                self.uia_cache.invalidate()

            results.append({"index": idx, "op": op.op, **res, "ms": round((time.perf_counter() - t0) * 1000.0, 3)})

        return {
            "ok": True,
            "done": done_flag,
            "executed": len(results),
            "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
            "steps": results,
        }

    def close(self) -> None:
        self.hold_mgr.release_all()
