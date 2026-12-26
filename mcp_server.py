#!/usr/bin/env python3
"""Ultra-thin 6-tool local stdio MCP server wrapping wincu (Windows Computer-Use)."""

from __future__ import annotations

import json
import sys
import time
import warnings
from typing import Any, Literal

# Keep stdout strictly clean for JSON-RPC stdio frames
warnings.filterwarnings("ignore")

# Enable Per-Monitor DPI v2 BEFORE importing pyautogui / uiautomation
from wincu import win32_core

win32_core.enable_dpi_awareness()

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from wincu import __version__, input_ctrl, state, uia_helper, vision

mcp = MCPServer(
    name="wincu",
    version=__version__,
    log_level="WARNING",
    instructions=(
        "Lightweight Windows desktop control (Unreal Engine, Blender, Chrome, Win32). "
        "Workflow: call screenshot(grid=100, cursor=True) for Unreal/Blender or screenshot(annotate=True) "
        "for Chrome/Win32, inspect the returned path with read_file, then call mouse/keyboard. "
        "If any tool returns error SECURE_DESKTOP_OR_UAC, TARGET_ELEVATED_UIPI, FAILSAFE_CORNER, or STOPPED_BY_USER, "
        "stop immediately and notify the user."
    ),
)


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _desktop_error(desktop: dict[str, Any]) -> dict[str, Any]:
    if desktop.get("isolated_desktop"):
        return {
            "ok": False,
            "error": "ISOLATED_DESKTOP",
            "message": (
                f"Isolated desktop '{desktop.get('thread_desktop')}' instead of '{desktop.get('desktop')}'."
            ),
            "desktop": desktop,
        }
    return {
        "ok": False,
        "error": "SECURE_DESKTOP_OR_UAC",
        "message": "Windows Secure Desktop (UAC or Lock Screen) is active; human intervention required.",
        "desktop": desktop,
    }


def _run_guarded(cmd_name: str, fn: Any, log_params: dict[str, Any] | None = None) -> str:
    try:
        res = fn()
        payload = res if isinstance(res, dict) and "ok" in res else {"ok": True, **res}
    except input_ctrl.FailsafeTriggeredError as exc:
        payload = {"ok": False, "error": exc.code, "message": str(exc)}
    except input_ctrl.SecurityBlockError as exc:
        payload = {"ok": False, "error": exc.code, "message": str(exc), **exc.details}
    except PermissionError as exc:
        desktop = win32_core.check_input_desktop()
        err_code = "ISOLATED_DESKTOP" if desktop.get("isolated_desktop") else "SECURE_DESKTOP_OR_UAC"
        payload = {"ok": False, "error": err_code, "message": str(exc), "desktop": desktop}
    except Exception as exc:
        payload = {"ok": False, "error": type(exc).__name__, "message": str(exc)}

    if log_params is not None:
        state.log_action(f"mcp:{cmd_name}", log_params, payload)
    return _json(payload)


@mcp.tool(
    description=(
        "Capture desktop/monitor/window screenshot to disk and return file path (view with read_file). "
        "Use grid=100, cursor=True for Unreal/Blender; annotate=True for Chrome/Win32 UIA boxes."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
)
def screenshot(
    path: str | None = None,
    window: str | None = None,
    monitor: int | None = None,
    region: str | None = None,
    grid: int | None = None,
    annotate: bool = False,
    cursor: bool = False,
    max_width: int | None = 1440,
    format: Literal["png", "jpg"] = "png",
) -> str:
    mw = max_width if (max_width is not None and max_width > 0) else None
    return _run_guarded(
        "screenshot",
        lambda: vision.take_screenshot(
            output_path=path,
            monitor=monitor,
            window_query=window,
            region=region,
            grid_step=grid,
            annotate=annotate,
            show_cursor=cursor,
            max_width=mw,
            img_format=format,
        ),
    )


@mcp.tool(
    description="List visible windows (action='list'), focus a window (action='focus', target='Title'), or check DPI/UAC/failsafe (action='status').",
    annotations=ToolAnnotations(readOnlyHint=False, openWorldHint=False),
)
def windows(
    action: Literal["list", "focus", "status"] = "list",
    target: str | None = None,
    filter: str | None = None,
    maximize: bool = False,
    restore: bool = False,
    include_all: bool = False,
) -> str:
    def _exec() -> dict[str, Any]:
        dpi_mode = win32_core.enable_dpi_awareness()
        desktop = win32_core.check_input_desktop()

        if action == "status":
            fg_hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
            fg_win = win32_core.get_window_info(fg_hwnd) if fg_hwnd else None
            pos = win32_core.get_cursor_pos()
            data: dict[str, Any] = {
                "ok": desktop["accessible"],
                "version": __version__,
                "dpi_mode": dpi_mode,
                "elevated": win32_core.is_current_process_elevated(),
                "stopped": state.is_stopped(),
                "failsafe_corner_active": (pos is not None and 0 <= pos[0] <= 2 and 0 <= pos[1] <= 2),
                "cursor": list(pos) if pos is not None else None,
                "desktop": desktop,
                "monitors": win32_core.get_monitors(),
                "foreground_window": fg_win,
            }
            if not desktop["accessible"]:
                err = _desktop_error(desktop)
                data["error"] = err["error"]
                data["message"] = err["message"]
            return data

        if not desktop["accessible"]:
            return _desktop_error(desktop)

        if action == "list":
            wins = win32_core.list_windows(include_all=include_all, title_filter=filter)
            return {"ok": True, "count": len(wins), "windows": wins}

        if action == "focus":
            if not target:
                return {"ok": False, "error": "MISSING_TARGET", "message": "Provide 'target' window title, process, or HWND."}
            win = win32_core.find_window(target)
            if not win:
                return {"ok": False, "error": "WINDOW_NOT_FOUND", "message": f"Window not found: {target}"}
            focused = win32_core.focus_window(win["hwnd"], maximize=maximize, restore=restore)
            updated = win32_core.get_window_info(win["hwnd"]) or win
            res: dict[str, Any] = {"ok": True, "focused": focused, "window": updated}
            if updated.get("elevated") is True and not win32_core.is_current_process_elevated():
                res["warning"] = "Target window is elevated (Admin); UIPI will block non-elevated input."
            return res

        return {"ok": False, "error": "INVALID_ACTION", "message": f"Unknown action: {action}"}

    log_params = {"action": action, "target": target} if action == "focus" else None
    return _run_guarded("windows", _exec, log_params=log_params)


@mcp.tool(
    description="Inspect Windows UI Automation elements (mode='elements') or modal/warning/file dialogs (mode='dialogs'). Caches element IDs for mouse(action='click_id').",
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
)
def ui_inspect(
    mode: Literal["elements", "dialogs"] = "elements",
    window: str | None = None,
    filter: str | None = None,
    max_elements: int = 100,
    depth: int = 10,
    include_all: bool = False,
) -> str:
    def _exec() -> dict[str, Any]:
        desktop = win32_core.check_input_desktop()
        if not desktop["accessible"]:
            return _desktop_error(desktop)
        if mode == "dialogs":
            return uia_helper.detect_dialogs(timeout=3.5)
        return uia_helper.collect_elements(
            window_query=window,
            max_depth=depth,
            max_elements=max_elements,
            timeout=4.0,
            include_all=include_all,
            text_filter=filter,
            save_cache=True,
        )

    return _run_guarded("ui_inspect", _exec)


@mcp.tool(
    description=(
        "Mouse actions: click, doubleclick, rightclick, middleclick, click_id, move, drag, scroll. "
        "Supports button='middle' and modifiers=['shift'] for Blender/Unreal viewports. Enforces failsafe & UAC/UIPI checks."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, openWorldHint=False),
)
def mouse(
    action: Literal["click", "doubleclick", "rightclick", "middleclick", "click_id", "move", "drag", "scroll"],
    x: int | None = None,
    y: int | None = None,
    x2: int | None = None,
    y2: int | None = None,
    element_id: int | None = None,
    button: Literal["left", "right", "middle"] | None = None,
    modifiers: list[str] | None = None,
    window: str | None = None,
    focus: bool = False,
    duration: float = 0.0,
    amount: int = 0,
    horizontal: bool = False,
) -> str:
    def _exec() -> dict[str, Any]:
        if action == "click_id":
            if element_id is None:
                return {"ok": False, "error": "MISSING_ELEMENT_ID", "message": "Provide element_id from ui_inspect or screenshot(annotate=True)."}
            cache = state.load_elements_cache()
            if not cache or not cache.get("elements"):
                return {"ok": False, "error": "NO_ELEMENT_CACHE", "message": "Run ui_inspect or screenshot(annotate=True) first."}
            match = next((e for e in cache["elements"] if int(e["id"]) == int(element_id)), None)
            if not match:
                return {"ok": False, "error": "ELEMENT_NOT_FOUND", "message": f"Element id {element_id} not in last snapshot."}
            cx, cy = match["center"]
            res = input_ctrl.click(x=cx, y=cy, button=button or "left", clicks=1, modifiers=modifiers)
            return {"ok": True, "element": match, **res}

        if action == "scroll":
            return input_ctrl.scroll(amount=amount, x=x, y=y, horizontal=horizontal, window=window)

        if x is None or y is None:
            return {"ok": False, "error": "MISSING_COORDS", "message": f"Action '{action}' requires x and y."}

        if action == "move":
            return input_ctrl.move(x=x, y=y, duration=duration or 0.1, window=window, focus=focus)

        if action == "drag":
            if x2 is None or y2 is None:
                return {"ok": False, "error": "MISSING_COORDS", "message": "drag requires x, y, x2, y2."}
            return input_ctrl.drag(
                x1=x,
                y1=y,
                x2=x2,
                y2=y2,
                button=button or "left",
                duration=duration if duration > 0 else 0.3,
                window=window,
                focus=focus,
                modifiers=modifiers,
            )

        btn = button or ("right" if action == "rightclick" else ("middle" if action == "middleclick" else "left"))
        clicks = 2 if action == "doubleclick" else 1
        return input_ctrl.click(
            x=x,
            y=y,
            button=btn,
            clicks=clicks,
            duration=duration,
            window=window,
            focus=focus,
            modifiers=modifiers,
        )

    return _run_guarded(
        "mouse",
        _exec,
        log_params={"action": action, "x": x, "y": y, "x2": x2, "y2": y2, "element_id": element_id, "button": button},
    )


@mcp.tool(
    description=(
        "Keyboard & clipboard: action='type' (Win32 Unicode, Turkish TR-Q safe), 'press' (single key), "
        "'hotkey' (keys=['ctrl','s'] or ['ctrl+shift+s']), 'clipboard_get', 'clipboard_set'."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, openWorldHint=False),
)
def keyboard(
    action: Literal["type", "press", "hotkey", "clipboard_get", "clipboard_set"],
    text: str | None = None,
    key: str | None = None,
    keys: list[str] | None = None,
    enter: bool = False,
    method: Literal["unicode", "clipboard", "pyautogui"] = "unicode",
    count: int = 1,
    delay: float = 0.008,
) -> str:
    def _exec() -> dict[str, Any]:
        if action == "type":
            if text is None:
                return {"ok": False, "error": "MISSING_TEXT", "message": "Provide 'text' to type."}
            return input_ctrl.type_text(text=text, method=method, delay=delay, enter=enter)
        if action == "press":
            if not key:
                return {"ok": False, "error": "MISSING_KEY", "message": "Provide 'key' to press."}
            return input_ctrl.press_key(key=key, count=count)
        if action == "hotkey":
            if not keys:
                return {"ok": False, "error": "MISSING_KEYS", "message": "Provide 'keys' list for hotkey."}
            return input_ctrl.hotkey(raw_keys=keys)
        if action == "clipboard_get":
            return {"ok": True, "text": win32_core.get_clipboard_text()}
        if action == "clipboard_set":
            val = text or ""
            win32_core.set_clipboard_text(val)
            return {"ok": True, "length": len(val)}
        return {"ok": False, "error": "INVALID_ACTION", "message": f"Unknown action: {action}"}

    log_params = {"action": action, "key": key, "keys": keys, "text_len": len(text) if text else 0}
    return _run_guarded("keyboard", _exec, log_params=log_params if action != "clipboard_get" else None)


@mcp.tool(
    description="Wait (aborts immediately on UAC/failsafe), wait_window, emergency stop/resume, doctor diagnostics, or 0-API instant desktop command.",
    annotations=ToolAnnotations(readOnlyHint=False, openWorldHint=False),
)
def control(
    action: Literal["wait", "wait_window", "stop", "resume", "doctor", "instant"],
    seconds: float = 1.0,
    target: str | None = None,
    timeout: float = 30.0,
    reason: str | None = None,
) -> str:
    def _exec() -> dict[str, Any]:
        if action == "doctor":
            from wincu.turbo import doctor as turbo_doctor

            return turbo_doctor.run_doctor(ping=False, probe_capture=False)
        if action == "instant":
            if not target:
                return {"ok": False, "error": "MISSING_TARGET", "message": "Provide command text in 'target'."}
            from wincu.turbo import action_dsl, instant_commands

            eng = instant_commands.InstantCommandEngine()
            hit = eng.match(target)
            if hit is None:
                return {"ok": False, "matched": False, "error": "NO_INSTANT_MATCH", "text": target}
            vs = win32_core.get_virtual_screen()
            mons = win32_core.get_monitors()
            rect = mons[0]["rect"] if mons else vs
            exe = action_dsl.ActionChunkExecutor()
            try:
                res = exe.execute_chunk(hit.ops, screen_rect=rect, dry_run=False)
                return {"ok": True, "matched": True, "intent": hit.intent, "reply": hit.reply, "result": res}
            finally:
                exe.close()
        if action == "stop":
            p = state.set_stopped(reason or "Stopped via MCP")
            return {"ok": True, "stopped": True, "stop_file": str(p)}
        if action == "resume":
            was = state.clear_stopped()
            return {"ok": True, "stopped": False, "was_stopped": was}
        if action == "wait":
            sec = max(0.0, float(seconds))
            deadline = time.monotonic() + sec
            while True:
                if state.is_stopped():
                    return {"ok": False, "error": "STOPPED_BY_USER", "message": "Stopped during wait."}
                desktop = win32_core.check_input_desktop()
                if not desktop["accessible"]:
                    return _desktop_error(desktop)
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                time.sleep(min(0.25, rem))
            return {"ok": True, "waited": sec}
        if action == "wait_window":
            if not target:
                return {"ok": False, "error": "MISSING_TARGET", "message": "Provide 'target' window title or process."}
            start = time.monotonic()
            deadline = start + max(0.1, float(timeout))
            while True:
                if state.is_stopped():
                    return {"ok": False, "error": "STOPPED_BY_USER", "message": "Stopped during wait_window."}
                desktop = win32_core.check_input_desktop()
                if not desktop["accessible"]:
                    err = _desktop_error(desktop)
                    err["elapsed"] = round(time.monotonic() - start, 2)
                    return err
                win = win32_core.find_window(target)
                if win:
                    return {"ok": True, "elapsed": round(time.monotonic() - start, 2), "window": win}
                if time.monotonic() >= deadline:
                    return {
                        "ok": False,
                        "error": "TIMEOUT",
                        "message": f"Window '{target}' did not appear within {timeout}s.",
                        "elapsed": round(time.monotonic() - start, 2),
                    }
                time.sleep(0.4)
        return {"ok": False, "error": "INVALID_ACTION", "message": f"Unknown action: {action}"}

    log_params = {"action": action, "reason": reason} if action in ("stop", "resume") else None
    return _run_guarded("control", _exec, log_params=log_params)


if __name__ == "__main__":
    mcp.run(transport="stdio")
