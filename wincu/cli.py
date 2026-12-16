"""Command-line interface for win-cu (Windows Computer-Use CLI)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

# Enable Per-Monitor DPI v2 BEFORE importing pyautogui / uiautomation,
# because pyautogui calls legacy SetProcessDPIAware() at import time.
from . import win32_core

win32_core.enable_dpi_awareness()

from . import __version__, input_ctrl, state, uia_helper, vision


def _emit(payload: dict[str, Any], pretty: bool = False) -> None:
    if pretty:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(payload, ensure_ascii=False))


def _desktop_block_payload(desktop: dict[str, Any]) -> tuple[dict[str, Any], int]:
    if desktop.get("isolated_desktop"):
        return {
            "ok": False,
            "error": "ISOLATED_DESKTOP",
            "message": (
                f"Process is running on an isolated/sandboxed desktop ('{desktop.get('thread_desktop')}') "
                f"instead of the interactive desktop ('{desktop.get('desktop')}'). "
                "Run from an interactive Windows terminal or a non-sandboxed tool."
            ),
            "desktop": desktop,
        }, state.EXIT_SECURITY_BLOCK
    return {
        "ok": False,
        "error": "SECURE_DESKTOP_OR_UAC",
        "message": "Windows Secure Desktop (UAC or Lock Screen) is active.",
        "desktop": desktop,
    }, state.EXIT_SECURITY_BLOCK


def _cmd_status(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    dpi_mode = win32_core.enable_dpi_awareness()
    desktop = win32_core.check_input_desktop()
    fg_hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
    fg_win = win32_core.get_window_info(fg_hwnd) if fg_hwnd else None
    pos = win32_core.get_cursor_pos()

    data: dict[str, Any] = {
        "ok": True,
        "version": __version__,
        "dpi_mode": dpi_mode,
        "elevated": win32_core.is_current_process_elevated(),
        "stopped": state.is_stopped(),
        "failsafe_corner_active": (pos is not None and 0 <= pos[0] <= 2 and 0 <= pos[1] <= 2),
        "cursor": list(pos) if pos is not None else None,
        "desktop": desktop,
        "virtual_screen": win32_core.get_virtual_screen(),
        "monitors": win32_core.get_monitors(),
        "foreground_window": fg_win,
    }
    if not desktop["accessible"]:
        err_payload, code = _desktop_block_payload(desktop)
        data["ok"] = False
        data["error"] = err_payload["error"]
        data["message"] = err_payload["message"]
        return data, code
    return data, state.EXIT_OK


def _cmd_screenshot(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    res = vision.take_screenshot(
        output_path=args.path,
        monitor=args.monitor,
        window_query=args.window,
        region=args.region,
        grid_step=args.grid,
        annotate=args.annotate,
        show_cursor=args.cursor,
        max_width=args.max_width,
        img_format=args.format,
        quality=args.quality,
    )
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_windows(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    win32_core.enable_dpi_awareness()
    desktop = win32_core.check_input_desktop()
    if not desktop["accessible"]:
        return _desktop_block_payload(desktop)
    wins = win32_core.list_windows(include_all=args.all, title_filter=args.filter)
    return {"ok": True, "count": len(wins), "windows": wins}, state.EXIT_OK


def _cmd_focus(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    win32_core.enable_dpi_awareness()
    desktop = win32_core.check_input_desktop()
    if not desktop["accessible"]:
        return _desktop_block_payload(desktop)

    win = win32_core.find_window(args.target)
    if not win:
        return {"ok": False, "error": "WINDOW_NOT_FOUND", "message": f"Window not found: {args.target}"}, state.EXIT_ERROR

    focused = win32_core.focus_window(win["hwnd"], maximize=args.maximize, restore=args.restore)
    updated = win32_core.get_window_info(win["hwnd"]) or win
    res: dict[str, Any] = {"ok": True, "focused": focused, "window": updated}
    if updated.get("elevated") is True and not win32_core.is_current_process_elevated():
        res["warning"] = "Target window is running elevated (Admin); UIPI will block non-elevated clicks/typing."
    return res, state.EXIT_OK


def _cmd_dialogs(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    desktop = win32_core.check_input_desktop()
    if not desktop["accessible"]:
        return _desktop_block_payload(desktop)
    res = uia_helper.detect_dialogs(timeout=args.timeout)
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_elements(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    desktop = win32_core.check_input_desktop()
    if not desktop["accessible"]:
        return _desktop_block_payload(desktop)

    res = uia_helper.collect_elements(
        window_query=args.window,
        max_depth=args.depth,
        max_elements=args.max,
        timeout=args.timeout,
        include_all=args.all,
        text_filter=args.filter,
        save_cache=True,
    )
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_click_id(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    cache = state.load_elements_cache()
    if not cache or not cache.get("elements"):
        return {
            "ok": False,
            "error": "NO_ELEMENT_CACHE",
            "message": "No cached elements found. Run 'cu elements', 'cu dialogs', or 'cu screenshot --annotate' first.",
        }, state.EXIT_ERROR

    match = next((e for e in cache["elements"] if int(e["id"]) == int(args.id)), None)
    if not match:
        return {
            "ok": False,
            "error": "ELEMENT_NOT_FOUND",
            "message": f"Element id {args.id} not found in last snapshot (count={len(cache['elements'])}).",
        }, state.EXIT_ERROR

    cx, cy = match["center"]
    button = "right" if args.right else ("middle" if args.middle else "left")
    clicks = 2 if args.double else 1
    res = input_ctrl.click(
        x=cx,
        y=cy,
        button=button,
        clicks=clicks,
        modifiers=args.mod,
        check_uipi=not args.no_uipi_check,
    )
    return {"ok": True, "element": match, **res}, state.EXIT_OK


def _cmd_click(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    res = input_ctrl.click(
        x=args.x,
        y=args.y,
        button=args.button,
        clicks=args.clicks,
        duration=args.duration,
        window=args.window,
        focus=args.focus,
        modifiers=args.mod,
        check_uipi=not args.no_uipi_check,
    )
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_move(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    res = input_ctrl.move(
        x=args.x,
        y=args.y,
        duration=args.duration,
        window=args.window,
        focus=args.focus,
    )
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_drag(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    res = input_ctrl.drag(
        x1=args.x1,
        y1=args.y1,
        x2=args.x2,
        y2=args.y2,
        button=args.button,
        duration=args.duration,
        window=args.window,
        focus=args.focus,
        modifiers=args.mod,
        check_uipi=not args.no_uipi_check,
    )
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_scroll(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    res = input_ctrl.scroll(
        amount=args.amount,
        x=args.x,
        y=args.y,
        horizontal=args.horizontal,
        window=args.window,
    )
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_type(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if args.stdin:
        text = sys.stdin.read()
    elif args.text is not None:
        text = args.text
    else:
        return {"ok": False, "error": "MISSING_TEXT", "message": "Provide text argument or --stdin."}, state.EXIT_ERROR

    res = input_ctrl.type_text(
        text=text,
        method=args.method,
        delay=args.delay,
        enter=args.enter,
        check_uipi=not args.no_uipi_check,
    )
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_press(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    res = input_ctrl.press_key(
        key=args.key,
        count=args.count,
        interval=args.interval,
        check_uipi=not args.no_uipi_check,
    )
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_hotkey(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    res = input_ctrl.hotkey(
        raw_keys=args.keys,
        interval=args.interval,
        check_uipi=not args.no_uipi_check,
    )
    return {"ok": True, **res}, state.EXIT_OK


def _cmd_wait(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    sec = max(0.0, float(args.seconds))
    deadline = time.monotonic() + sec
    while True:
        # Poll failsafe & UAC while waiting so we never sleep blindly through an abort or UAC prompt
        if state.is_stopped():
            return {"ok": False, "error": "STOPPED_BY_USER", "message": "Stopped during wait."}, state.EXIT_FAILSAFE
        desktop = win32_core.check_input_desktop()
        if not desktop["accessible"]:
            return _desktop_block_payload(desktop)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.25, remaining))
    return {"ok": True, "waited": sec}, state.EXIT_OK


def _cmd_wait_window(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    win32_core.enable_dpi_awareness()
    start = time.monotonic()
    deadline = start + max(0.1, float(args.timeout))
    while True:
        if state.is_stopped():
            return {"ok": False, "error": "STOPPED_BY_USER", "message": "Stopped during wait-window."}, state.EXIT_FAILSAFE
        desktop = win32_core.check_input_desktop()
        if not desktop["accessible"]:
            payload, code = _desktop_block_payload(desktop)
            payload["elapsed"] = round(time.monotonic() - start, 2)
            return payload, code

        win = win32_core.find_window(args.target)
        if win:
            return {
                "ok": True,
                "elapsed": round(time.monotonic() - start, 2),
                "window": win,
            }, state.EXIT_OK

        if time.monotonic() >= deadline:
            return {
                "ok": False,
                "error": "TIMEOUT",
                "message": f"Window '{args.target}' did not appear within {args.timeout}s.",
                "elapsed": round(time.monotonic() - start, 2),
            }, state.EXIT_ERROR
        time.sleep(max(0.1, float(args.interval)))


def _cmd_clipboard(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if args.action == "get":
        return {"ok": True, "text": win32_core.get_clipboard_text()}, state.EXIT_OK
    if args.action == "set":
        text = sys.stdin.read() if args.stdin else (args.text or "")
        win32_core.set_clipboard_text(text)
        return {"ok": True, "length": len(text)}, state.EXIT_OK
    return {"ok": False, "error": "INVALID_ACTION"}, state.EXIT_ERROR


def _cmd_stop(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    reason = " ".join(args.reason) if args.reason else "Stopped by user"
    path = state.set_stopped(reason)
    return {"ok": True, "stopped": True, "stop_file": str(path), "reason": reason}, state.EXIT_OK


def _cmd_resume(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    removed = state.clear_stopped()
    return {"ok": True, "stopped": False, "was_stopped": removed}, state.EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cu",
        description="win-cu: Lightweight DPI-aware Windows Computer-Use CLI for AI agents (Unreal, Blender, Chrome, Win32).",
    )
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    sub = parser.add_subparsers(dest="command", required=True)

    # status / screen-info
    p_status = sub.add_parser("status", aliases=["screen-info", "info"], help="Screen, DPI, cursor, UAC/elevation status")
    p_status.set_defaults(func=_cmd_status)

    # screenshot
    p_ss = sub.add_parser("screenshot", aliases=["ss"], help="Capture screenshot with optional --grid or --annotate")
    p_ss.add_argument("path", nargs="?", default=None, help="Output path (default: .cu_state/latest.png)")
    p_ss.add_argument("--monitor", type=int, default=None, help="Monitor index (0=all combined, 1=primary, 2=...)")
    p_ss.add_argument("--window", type=str, default=None, help="Capture specific window by title/process/HWND")
    p_ss.add_argument("--region", type=str, default=None, help="Capture region 'x,y,width,height'")
    p_ss.add_argument("--grid", nargs="?", const=100, type=int, default=None, help="Draw coordinate grid overlay (default step: 100px)")
    p_ss.add_argument("--annotate", action="store_true", help="Draw numbered Set-of-Mark UIA element boxes")
    p_ss.add_argument("--cursor", action="store_true", help="Draw red crosshair at current cursor position")
    p_ss.add_argument("--max-width", type=int, default=None, help="Downscale width while preserving true screen coordinate labels")
    p_ss.add_argument("--format", choices=["png", "jpg"], default="png", help="Image format")
    p_ss.add_argument("--quality", type=int, default=85, help="JPEG quality (1-100)")
    p_ss.set_defaults(func=_cmd_screenshot)

    # windows
    p_win = sub.add_parser("windows", aliases=["wins"], help="List visible windows")
    p_win.add_argument("--all", action="store_true", help="Include tool/untitled/cloaked windows")
    p_win.add_argument("--filter", type=str, default=None, help="Filter by title/process substring")
    p_win.set_defaults(func=_cmd_windows)

    # focus
    p_focus = sub.add_parser("focus", help="Bring a window to the foreground")
    p_focus.add_argument("target", type=str, help="Window title substring, process name, or HWND")
    p_focus.add_argument("--maximize", action="store_true", help="Maximize window")
    p_focus.add_argument("--restore", action="store_true", help="Restore minimized/maximized window")
    p_focus.set_defaults(func=_cmd_focus)

    # dialogs
    p_dlg = sub.add_parser("dialogs", help="Detect visible modal dialogs, alerts, and popups with clickable buttons")
    p_dlg.add_argument("--timeout", type=float, default=3.5, help="UIA scan timeout in seconds")
    p_dlg.set_defaults(func=_cmd_dialogs)

    # elements
    p_el = sub.add_parser("elements", aliases=["tree"], help="List interactive Windows UI Automation elements")
    p_el.add_argument("--window", type=str, default=None, help="Target window (default: foreground)")
    p_el.add_argument("--depth", type=int, default=10, help="Max UIA tree depth")
    p_el.add_argument("--max", type=int, default=120, help="Max elements to collect")
    p_el.add_argument("--timeout", type=float, default=4.0, help="Scan timeout in seconds")
    p_el.add_argument("--filter", type=str, default=None, help="Filter by name/automation_id/type")
    p_el.add_argument("--all", action="store_true", help="Include non-interactive elements too")
    p_el.set_defaults(func=_cmd_elements)

    # click-id
    p_cid = sub.add_parser("click-id", help="Click a cached UIA element by its ID from elements/dialogs/annotate")
    p_cid.add_argument("id", type=int, help="Element ID")
    p_cid.add_argument("--double", action="store_true", help="Double-click")
    p_cid.add_argument("--right", action="store_true", help="Right-click")
    p_cid.add_argument("--middle", action="store_true", help="Middle-click")
    p_cid.add_argument("--mod", nargs="*", default=[], help="Hold modifier keys (shift, ctrl, alt)")
    p_cid.add_argument("--no-uipi-check", action="store_true", help="Skip pre-click UIPI check")
    p_cid.set_defaults(func=_cmd_click_id)

    # click / doubleclick / rightclick / middleclick
    def _add_click_cmd(name: str, default_button: str, default_clicks: int, help_text: str):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("x", type=int)
        p.add_argument("y", type=int)
        p.add_argument("--button", choices=["left", "right", "middle"], default=default_button)
        p.add_argument("--clicks", type=int, default=default_clicks)
        p.add_argument("--duration", type=float, default=0.0, help="Mouse move duration in seconds")
        p.add_argument("--window", type=str, default=None, help="Treat x,y as relative to matching window")
        p.add_argument("--focus", action="store_true", help="Focus --window before clicking")
        p.add_argument("--mod", nargs="*", default=[], help="Hold modifier keys during click (shift, ctrl, alt)")
        p.add_argument("--no-uipi-check", action="store_true", help="Skip pre-click UIPI check")
        p.set_defaults(func=_cmd_click)

    _add_click_cmd("click", "left", 1, "Click at (x, y)")
    _add_click_cmd("doubleclick", "left", 2, "Double-click at (x, y)")
    _add_click_cmd("rightclick", "right", 1, "Right-click at (x, y)")
    _add_click_cmd("middleclick", "middle", 1, "Middle-click at (x, y)")

    # move
    p_move = sub.add_parser("move", help="Move mouse cursor to (x, y)")
    p_move.add_argument("x", type=int)
    p_move.add_argument("y", type=int)
    p_move.add_argument("--duration", type=float, default=0.1)
    p_move.add_argument("--window", type=str, default=None)
    p_move.add_argument("--focus", action="store_true")
    p_move.set_defaults(func=_cmd_move)

    # drag
    p_drag = sub.add_parser("drag", help="Drag mouse from (x1, y1) to (x2, y2) — supports left/right/middle + --mod")
    p_drag.add_argument("x1", type=int)
    p_drag.add_argument("y1", type=int)
    p_drag.add_argument("x2", type=int)
    p_drag.add_argument("y2", type=int)
    p_drag.add_argument("--button", choices=["left", "right", "middle"], default="left")
    p_drag.add_argument("--duration", type=float, default=0.3)
    p_drag.add_argument("--window", type=str, default=None)
    p_drag.add_argument("--focus", action="store_true")
    p_drag.add_argument("--mod", nargs="*", default=[], help="Hold modifier keys during drag (e.g. shift for Blender pan)")
    p_drag.add_argument("--no-uipi-check", action="store_true")
    p_drag.set_defaults(func=_cmd_drag)

    # scroll
    p_scroll = sub.add_parser("scroll", help="Scroll mouse wheel (positive=up, negative=down)")
    p_scroll.add_argument("amount", type=int, help="Scroll clicks (e.g. 300 or -300)")
    p_scroll.add_argument("--x", type=int, default=None)
    p_scroll.add_argument("--y", type=int, default=None)
    p_scroll.add_argument("--horizontal", action="store_true")
    p_scroll.add_argument("--window", type=str, default=None)
    p_scroll.set_defaults(func=_cmd_scroll)

    # type
    p_type = sub.add_parser("type", help="Type Unicode text (Turkish TR-Q safe via Win32 SendInput)")
    p_type.add_argument("text", nargs="?", default=None, help="Text to type")
    p_type.add_argument("--stdin", action="store_true", help="Read text from stdin")
    p_type.add_argument("--method", choices=["unicode", "clipboard", "pyautogui"], default="unicode")
    p_type.add_argument("--delay", type=float, default=0.008)
    p_type.add_argument("--enter", action="store_true", help="Press Enter after typing")
    p_type.add_argument("--no-uipi-check", action="store_true")
    p_type.set_defaults(func=_cmd_type)

    # press
    p_press = sub.add_parser("press", help="Press a single key (enter, esc, tab, f2, delete, space, ...)")
    p_press.add_argument("key", type=str)
    p_press.add_argument("--count", type=int, default=1)
    p_press.add_argument("--interval", type=float, default=0.05)
    p_press.add_argument("--no-uipi-check", action="store_true")
    p_press.set_defaults(func=_cmd_press)

    # hotkey
    p_hk = sub.add_parser("hotkey", help="Press key combination (e.g. 'ctrl+s' or 'ctrl shift s')")
    p_hk.add_argument("keys", nargs="+", help="Keys (supports '+' or space separated)")
    p_hk.add_argument("--interval", type=float, default=0.03)
    p_hk.add_argument("--no-uipi-check", action="store_true")
    p_hk.set_defaults(func=_cmd_hotkey)

    # wait / wait-window
    p_wait = sub.add_parser("wait", help="Sleep N seconds while monitoring failsafe and UAC")
    p_wait.add_argument("seconds", type=float)
    p_wait.set_defaults(func=_cmd_wait)

    p_ww = sub.add_parser("wait-window", help="Wait until a window appears (aborts immediately on UAC)")
    p_ww.add_argument("target", type=str, help="Window title substring or process name")
    p_ww.add_argument("--timeout", type=float, default=30.0)
    p_ww.add_argument("--interval", type=float, default=0.5)
    p_ww.set_defaults(func=_cmd_wait_window)

    # clipboard
    p_cb = sub.add_parser("clipboard", help="Get or set Windows clipboard text")
    p_cb.add_argument("action", choices=["get", "set"])
    p_cb.add_argument("text", nargs="?", default=None)
    p_cb.add_argument("--stdin", action="store_true")
    p_cb.set_defaults(func=_cmd_clipboard)

    # stop / resume
    p_stop = sub.add_parser("stop", help="Activate emergency kill-switch (blocks all input commands)")
    p_stop.add_argument("reason", nargs="*", help="Optional reason")
    p_stop.set_defaults(func=_cmd_stop)

    p_resume = sub.add_parser("resume", help="Clear emergency kill-switch")
    p_resume.set_defaults(func=_cmd_resume)

    return parser


def main(argv: list[str] | None = None) -> int:
    # Ensure UTF-8 stdout on Windows PowerShell / cmd
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = build_parser()
    args = parser.parse_args(argv)
    cmd_name = args.command

    # Log-worthy mutating commands
    logged_cmds = {"click", "doubleclick", "rightclick", "middleclick", "click-id", "drag", "scroll", "type", "press", "hotkey", "focus", "stop", "resume"}

    try:
        payload, code = args.func(args)
    except input_ctrl.FailsafeTriggeredError as exc:
        payload = {"ok": False, "error": exc.code, "message": str(exc)}
        code = state.EXIT_FAILSAFE
    except input_ctrl.SecurityBlockError as exc:
        payload = {"ok": False, "error": exc.code, "message": str(exc), **exc.details}
        code = state.EXIT_SECURITY_BLOCK
    except PermissionError as exc:
        desktop = win32_core.check_input_desktop()
        err_code = "ISOLATED_DESKTOP" if desktop.get("isolated_desktop") else "SECURE_DESKTOP_OR_UAC"
        payload = {"ok": False, "error": err_code, "message": str(exc), "desktop": desktop}
        code = state.EXIT_SECURITY_BLOCK
    except Exception as exc:
        payload = {"ok": False, "error": type(exc).__name__, "message": str(exc)}
        code = state.EXIT_ERROR

    if cmd_name in logged_cmds:
        safe_params = {k: v for k, v in vars(args).items() if k not in ("func", "pretty")}
        state.log_action(cmd_name, safe_params, payload)

    _emit(payload, pretty=args.pretty)
    return code
