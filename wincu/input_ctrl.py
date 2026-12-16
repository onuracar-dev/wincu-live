"""Safe mouse & keyboard automation built on PyAutoGUI + Win32 SendInput."""

from __future__ import annotations

import time
from typing import Any

import pyautogui

from . import state, win32_core

# Hard safety defaults: dragging cursor to top-left corner (0, 0) aborts immediately
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.02

KEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "ctl": "ctrl",
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "super": "win",
    "cmd": "win",
    "windows": "win",
    "meta": "win",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "bs": "backspace",
    "ins": "insert",
    "spc": "space",
}


class FailsafeTriggeredError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class SecurityBlockError(RuntimeError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def normalize_key(key: str) -> str:
    k = key.strip().lower()
    return KEY_ALIASES.get(k, k)


def parse_hotkey_args(raw_keys: list[str]) -> list[str]:
    """Accept either ['ctrl+shift+s'] or ['ctrl', 'shift', 's']."""
    tokens: list[str] = []
    for item in raw_keys:
        if "+" in item and item != "+":
            parts = [p for p in item.split("+") if p]
            tokens.extend(parts)
        else:
            tokens.append(item)
    return [normalize_key(t) for t in tokens if t.strip()]


def pre_action_guard(
    target_xy: tuple[int, int] | None = None,
    check_uipi: bool = True,
) -> dict[str, Any]:
    """Run all safety and Windows security boundary checks before sending any input."""
    win32_core.enable_dpi_awareness()

    # 1. Explicit user stop lockfile
    if state.is_stopped():
        raise FailsafeTriggeredError(
            "STOPPED_BY_USER",
            f"Emergency stop is active ({state.get_stop_file()}). Run 'cu resume' to re-enable input.",
        )

    # 2. Desktop / UAC / Sandbox check BEFORE cursor check (isolated desktop blocks GetCursorPos)
    desktop = win32_core.check_input_desktop()
    if not desktop["accessible"]:
        if desktop.get("isolated_desktop"):
            raise SecurityBlockError(
                "ISOLATED_DESKTOP",
                f"Process is running on an isolated/sandboxed desktop ('{desktop.get('thread_desktop')}') "
                f"instead of the interactive desktop ('{desktop.get('desktop')}'). "
                "Desktop input/capture requires running on the interactive Windows desktop.",
                {"desktop": desktop},
            )
        raise SecurityBlockError(
            "SECURE_DESKTOP_OR_UAC",
            "Windows Secure Desktop is active (UAC prompt or Lock Screen). Software input cannot access Secure Desktop; human intervention is required.",
            {"desktop": desktop},
        )

    # 3. Corner failsafe check (top-left of primary monitor: 0..2, 0..2)
    pos = win32_core.get_cursor_pos()
    if pos is not None:
        cx, cy = pos
        if 0 <= cx <= 2 and 0 <= cy <= 2:
            raise FailsafeTriggeredError(
                "FAILSAFE_CORNER",
                f"Failsafe triggered: cursor is at top-left corner ({cx}, {cy}). Move mouse away to continue.",
            )
    else:
        cx, cy = -1, -1

    # 4. UIPI elevation check on target coordinate (prevent silent failure on Admin windows)
    target_win = None
    if target_xy is not None and check_uipi:
        target_win = win32_core.get_window_at_point(target_xy[0], target_xy[1])
        if target_win and target_win.get("elevated") is True and not win32_core.is_current_process_elevated():
            raise SecurityBlockError(
                "TARGET_ELEVATED_UIPI",
                f"Target window '{target_win.get('title')}' ({target_win.get('process')}) is running elevated (Admin). "
                "Windows UIPI blocks input from a non-elevated CLI. Complete this step manually or use a non-elevated workflow.",
                {"target_window": target_win},
            )

    return {"cursor": [cx, cy], "target_window": target_win}


def resolve_coords(x: int, y: int, window_query: str | None = None, auto_focus: bool = False) -> tuple[int, int, dict[str, Any] | None]:
    """Convert optional window-relative coordinates into absolute physical screen coordinates."""
    if not window_query:
        return int(x), int(y), None
    win = win32_core.find_window(window_query)
    if not win:
        raise ValueError(f"Window not found: {window_query}")
    if auto_focus:
        win32_core.focus_window(win["hwnd"])
        win = win32_core.get_window_info(win["hwnd"]) or win
    abs_x = int(win["rect"]["x"]) + int(x)
    abs_y = int(win["rect"]["y"]) + int(y)
    return abs_x, abs_y, win


def click(
    x: int,
    y: int,
    button: str = "left",
    clicks: int = 1,
    interval: float = 0.08,
    duration: float = 0.0,
    window: str | None = None,
    focus: bool = False,
    modifiers: list[str] | None = None,
    check_uipi: bool = True,
) -> dict[str, Any]:
    abs_x, abs_y, win = resolve_coords(x, y, window, auto_focus=focus)
    guard = pre_action_guard((abs_x, abs_y), check_uipi=check_uipi)

    mods = [normalize_key(m) for m in (modifiers or []) if m.strip()]
    try:
        for m in mods:
            pyautogui.keyDown(m)
        if duration > 0:
            pyautogui.moveTo(abs_x, abs_y, duration=duration)
        pyautogui.click(x=abs_x, y=abs_y, clicks=clicks, interval=interval, button=button)
    except pyautogui.FailSafeException as exc:
        raise FailsafeTriggeredError("FAILSAFE_CORNER", str(exc)) from exc
    finally:
        for m in reversed(mods):
            try:
                pyautogui.keyUp(m)
            except Exception:
                pass

    return {
        "x": abs_x,
        "y": abs_y,
        "button": button,
        "clicks": clicks,
        "modifiers": mods,
        "window": win["title"] if win else (guard["target_window"]["title"] if guard["target_window"] else None),
    }


def move(
    x: int,
    y: int,
    duration: float = 0.1,
    window: str | None = None,
    focus: bool = False,
) -> dict[str, Any]:
    abs_x, abs_y, win = resolve_coords(x, y, window, auto_focus=focus)
    pre_action_guard(None, check_uipi=False)
    try:
        pyautogui.moveTo(abs_x, abs_y, duration=duration)
    except pyautogui.FailSafeException as exc:
        raise FailsafeTriggeredError("FAILSAFE_CORNER", str(exc)) from exc
    return {"x": abs_x, "y": abs_y, "window": win["title"] if win else None}


def drag(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    button: str = "left",
    duration: float = 0.3,
    window: str | None = None,
    focus: bool = False,
    modifiers: list[str] | None = None,
    check_uipi: bool = True,
) -> dict[str, Any]:
    ax1, ay1, win = resolve_coords(x1, y1, window, auto_focus=focus)
    ax2, ay2, _ = resolve_coords(x2, y2, window, auto_focus=False)
    pre_action_guard((ax1, ay1), check_uipi=check_uipi)

    mods = [normalize_key(m) for m in (modifiers or []) if m.strip()]
    try:
        pyautogui.moveTo(ax1, ay1)
        for m in mods:
            pyautogui.keyDown(m)
        pyautogui.mouseDown(x=ax1, y=ay1, button=button)
        pyautogui.moveTo(ax2, ay2, duration=max(duration, 0.05))
        pyautogui.mouseUp(x=ax2, y=ay2, button=button)
    except pyautogui.FailSafeException as exc:
        raise FailsafeTriggeredError("FAILSAFE_CORNER", str(exc)) from exc
    finally:
        for m in reversed(mods):
            try:
                pyautogui.keyUp(m)
            except Exception:
                pass

    return {
        "from": [ax1, ay1],
        "to": [ax2, ay2],
        "button": button,
        "duration": duration,
        "modifiers": mods,
        "window": win["title"] if win else None,
    }


def scroll(
    amount: int,
    x: int | None = None,
    y: int | None = None,
    horizontal: bool = False,
    window: str | None = None,
) -> dict[str, Any]:
    target_xy = None
    if x is not None and y is not None:
        ax, ay, _ = resolve_coords(x, y, window, auto_focus=False)
        target_xy = (ax, ay)
    pre_action_guard(target_xy, check_uipi=target_xy is not None)
    try:
        if target_xy is not None:
            pyautogui.moveTo(target_xy[0], target_xy[1])
        if horizontal:
            pyautogui.hscroll(amount)
        else:
            pyautogui.scroll(amount)
    except pyautogui.FailSafeException as exc:
        raise FailsafeTriggeredError("FAILSAFE_CORNER", str(exc)) from exc
    cur = win32_core.get_cursor_pos()
    return {
        "amount": amount,
        "horizontal": horizontal,
        "at": list(target_xy) if target_xy else (list(cur) if cur else None),
    }


def type_text(
    text: str,
    method: str = "unicode",
    delay: float = 0.008,
    enter: bool = False,
    check_uipi: bool = True,
) -> dict[str, Any]:
    pre_action_guard(None, check_uipi=False)
    fg = win32_core.user32.GetForegroundWindow() or 0
    fg_info = win32_core.get_window_info(fg) if fg else None

    if check_uipi and fg_info and fg_info.get("elevated") is True and not win32_core.is_current_process_elevated():
        raise SecurityBlockError(
            "TARGET_ELEVATED_UIPI",
            f"Foreground window '{fg_info.get('title')}' ({fg_info.get('process')}) is running elevated (Admin). "
            "Windows UIPI blocks keyboard input from a non-elevated CLI.",
            {"foreground_window": fg_info},
        )

    if method == "unicode":
        win32_core.send_unicode_text(text, delay=delay)
    elif method == "clipboard":
        previous = None
        try:
            previous = win32_core.get_clipboard_text()
        except Exception:
            previous = None
        win32_core.set_clipboard_text(text)
        time.sleep(0.03)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.08)
        if previous is not None:
            try:
                win32_core.set_clipboard_text(previous)
            except Exception:
                pass
    elif method == "pyautogui":
        try:
            pyautogui.write(text, interval=delay)
        except pyautogui.FailSafeException as exc:
            raise FailsafeTriggeredError("FAILSAFE_CORNER", str(exc)) from exc
    else:
        raise ValueError(f"Unknown type method: {method}")

    if enter:
        pyautogui.press("enter")

    return {
        "length": len(text),
        "method": method,
        "enter": enter,
        "foreground_window": fg_info["title"] if fg_info else None,
    }


def press_key(key: str, count: int = 1, interval: float = 0.05, check_uipi: bool = True) -> dict[str, Any]:
    pre_action_guard(None, check_uipi=False)
    fg = win32_core.user32.GetForegroundWindow() or 0
    fg_info = win32_core.get_window_info(fg) if fg else None

    if check_uipi and fg_info and fg_info.get("elevated") is True and not win32_core.is_current_process_elevated():
        raise SecurityBlockError(
            "TARGET_ELEVATED_UIPI",
            f"Foreground window '{fg_info.get('title')}' is elevated (Admin); UIPI blocks input.",
            {"foreground_window": fg_info},
        )

    k = normalize_key(key)
    try:
        pyautogui.press(k, presses=count, interval=interval)
    except pyautogui.FailSafeException as exc:
        raise FailsafeTriggeredError("FAILSAFE_CORNER", str(exc)) from exc
    return {"key": k, "count": count, "foreground_window": fg_info["title"] if fg_info else None}


def hotkey(raw_keys: list[str], interval: float = 0.03, check_uipi: bool = True) -> dict[str, Any]:
    pre_action_guard(None, check_uipi=False)
    fg = win32_core.user32.GetForegroundWindow() or 0
    fg_info = win32_core.get_window_info(fg) if fg else None

    if check_uipi and fg_info and fg_info.get("elevated") is True and not win32_core.is_current_process_elevated():
        raise SecurityBlockError(
            "TARGET_ELEVATED_UIPI",
            f"Foreground window '{fg_info.get('title')}' is elevated (Admin); UIPI blocks input.",
            {"foreground_window": fg_info},
        )

    keys = parse_hotkey_args(raw_keys)
    if not keys:
        raise ValueError("No keys provided to hotkey")
    try:
        pyautogui.hotkey(*keys, interval=interval)
    except pyautogui.FailSafeException as exc:
        raise FailsafeTriggeredError("FAILSAFE_CORNER", str(exc)) from exc
    return {"keys": keys, "foreground_window": fg_info["title"] if fg_info else None}
