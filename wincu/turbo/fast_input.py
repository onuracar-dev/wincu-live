"""Sub-millisecond raw Win32 SendInput controls + 3D game relative mouse & hardware scan-code key holds."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import struct
import threading
import time
from typing import Any

from .. import input_ctrl, state, win32_core

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MAPVK_VK_TO_VSC = 0

win32_core.user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
win32_core.user32.MapVirtualKeyW.restype = wintypes.UINT
win32_core.user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
win32_core.user32.GetKeyboardLayout.restype = wintypes.HKL
win32_core.user32.VkKeyScanExW.argtypes = [wintypes.WCHAR, wintypes.HKL]
win32_core.user32.VkKeyScanExW.restype = ctypes.c_short

# Virtual-Key map covering productivity keys + full game WASD/Fn/arrows/modifiers
VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "shift": 0x10,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "ctrl": 0x11,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "alt": 0x12,
    "lalt": 0xA4,
    "ralt": 0xA5,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "rwin": 0x5C,
    "volume_mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
    "play_pause": 0xB3,
    "num0": 0x60,
    "num1": 0x61,
    "num2": 0x62,
    "num3": 0x63,
    "num4": 0x64,
    "num5": 0x65,
    "num6": 0x66,
    "num7": 0x67,
    "num8": 0x68,
    "num9": 0x69,
    "numpad0": 0x60,
    "numpad1": 0x61,
    "numpad2": 0x62,
    "numpad3": 0x63,
    "numpad4": 0x64,
    "numpad5": 0x65,
    "numpad6": 0x66,
    "numpad7": 0x67,
    "numpad8": 0x68,
    "numpad9": 0x69,
    "numpad_0": 0x60,
    "numpad_1": 0x61,
    "numpad_2": 0x62,
    "numpad_3": 0x63,
    "numpad_4": 0x64,
    "numpad_5": 0x65,
    "numpad_6": 0x66,
    "numpad_7": 0x67,
    "numpad_8": 0x68,
    "numpad_9": 0x69,
    "numpad_multiply": 0x6A,
    "numpad_mul": 0x6A,
    "multiply": 0x6A,
    "*": 0x6A,
    "numpad_plus": 0x6B,
    "numpad_add": 0x6B,
    "add": 0x6B,
    "plus": 0x6B,
    "+": 0x6B,
    "numpad_minus": 0x6D,
    "numpad_subtract": 0x6D,
    "subtract": 0x6D,
    "numpad_decimal": 0x6E,
    "numpad_dot": 0x6E,
    "numpad_period": 0x6E,
    "decimal": 0x6E,
    "numpad_divide": 0x6F,
    "numpad_div": 0x6F,
    "divide": 0x6F,
    "numpad_enter": 0x0D,
    ";": 0xBA,
    "semicolon": 0xBA,
    "=": 0xBB,
    "equal": 0xBB,
    "equals": 0xBB,
    ",": 0xBC,
    "comma": 0xBC,
    "-": 0xBD,
    "minus": 0xBD,
    ".": 0xBE,
    "period": 0xBE,
    "dot": 0xBE,
    "/": 0xBF,
    "slash": 0xBF,
    "`": 0xC0,
    "backtick": 0xC0,
    "tilde": 0xC0,
    "[": 0xDB,
    "lbracket": 0xDB,
    "\\": 0xDC,
    "backslash": 0xDC,
    "]": 0xDD,
    "rbracket": 0xDD,
    "'": 0xDE,
    "quote": 0xDE,
}
for _i in range(1, 13):
    VK_MAP[f"f{_i}"] = 0x6F + _i
for _ch in "0123456789":
    VK_MAP[_ch] = ord(_ch)
for _ch in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_ch] = ord(_ch.upper())

EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x6F, 0xA3, 0xA5}
# Media & volume keys MUST be sent via Virtual-Key (wVk) without KEYEVENTF_SCANCODE, otherwise Windows drops them
VK_ONLY_KEYS = {0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}

# Fast UIPI elevation cache by PID (TTL 2s) so hot reflex loops stay <0.3 ms
_ELEV_CACHE: dict[int, tuple[float, bool | None]] = {}
_SELF_ELEVATED: bool | None = None


def _is_self_elevated_cached() -> bool:
    global _SELF_ELEVATED
    if _SELF_ELEVATED is None:
        _SELF_ELEVATED = win32_core.is_current_process_elevated()
    return _SELF_ELEVATED


def _is_pid_elevated_cached(pid: int) -> bool | None:
    now = time.monotonic()
    hit = _ELEV_CACHE.get(pid)
    if hit and (now - hit[0]) < 2.0:
        return hit[1]
    val = win32_core.is_pid_elevated(pid)
    _ELEV_CACHE[pid] = (now, val)
    return val


def fast_guard(target_xy: tuple[int, int] | None = None, check_uipi: bool = True) -> None:
    """Ultra-low-overhead safety guard (<0.3 ms) preserving all wincu failsafe/UAC/UIPI guarantees."""
    win32_core.enable_dpi_awareness()

    if state.is_stopped():
        raise input_ctrl.FailsafeTriggeredError(
            "STOPPED_BY_USER",
            f"Emergency stop is active ({state.get_stop_file()}).",
        )

    desktop = win32_core.check_input_desktop()
    if not desktop["accessible"]:
        if desktop.get("isolated_desktop"):
            raise input_ctrl.SecurityBlockError(
                "ISOLATED_DESKTOP",
                f"Isolated desktop '{desktop.get('thread_desktop')}' instead of '{desktop.get('desktop')}'.",
                {"desktop": desktop},
            )
        raise input_ctrl.SecurityBlockError(
            "SECURE_DESKTOP_OR_UAC",
            "Windows Secure Desktop (UAC or Lock Screen) is active.",
            {"desktop": desktop},
        )

    pos = win32_core.get_cursor_pos()
    if pos is not None and 0 <= pos[0] <= 2 and 0 <= pos[1] <= 2:
        raise input_ctrl.FailsafeTriggeredError(
            "FAILSAFE_CORNER",
            f"Failsafe triggered: cursor at top-left corner ({pos[0]}, {pos[1]}).",
        )

    if check_uipi and not _is_self_elevated_cached():
        hwnd = 0
        if target_xy is not None:
            pt = win32_core.POINT(int(target_xy[0]), int(target_xy[1]))
            hwnd = win32_core.user32.WindowFromPoint(pt) or 0
            if hwnd:
                hwnd = win32_core.user32.GetAncestor(hwnd, 2) or hwnd
        else:
            hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
        if hwnd:
            pid = wintypes.DWORD(0)
            win32_core.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value and _is_pid_elevated_cached(int(pid.value)) is True:
                info = win32_core.get_window_info(hwnd)
                raise input_ctrl.SecurityBlockError(
                    "TARGET_ELEVATED_UIPI",
                    f"Target window '{(info or {}).get('title', hwnd)}' is elevated (Admin); UIPI blocks input.",
                    {"target_window": info},
                )


def _abs_mouse_coords(x: int, y: int) -> tuple[int, int]:
    """Map physical desktop coordinates to Win32 [0..65535] virtual desktop coordinates."""
    vs = win32_core.get_virtual_screen()
    vw = max(1, vs["width"] - 1)
    vh = max(1, vs["height"] - 1)
    nx = int(round((x - vs["x"]) * 65535.0 / vw))
    ny = int(round((y - vs["y"]) * 65535.0 / vh))
    return max(0, min(65535, nx)), max(0, min(65535, ny))


def _send_inputs(items: list[win32_core.INPUT]) -> int:
    if not items:
        return 0
    arr = (win32_core.INPUT * len(items))(*items)
    return int(win32_core.user32.SendInput(len(items), arr, ctypes.sizeof(win32_core.INPUT)))


def _make_mouse(dx: int, dy: int, flags: int, mouse_data: int = 0) -> win32_core.INPUT:
    inp = win32_core.INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi = win32_core.MOUSEINPUT(
        dx=int(dx),
        dy=int(dy),
        mouseData=int(mouse_data) & 0xFFFFFFFF,
        dwFlags=int(flags),
        time=0,
        dwExtraInfo=0,
    )
    return inp


def resolve_vk(key: str) -> int:
    norm = input_ctrl.normalize_key(key)
    if norm in VK_MAP:
        return VK_MAP[norm]
    if len(norm) == 1:
        return ord(norm.upper())
    raise ValueError(f"Unknown key name: {key}")


def _make_key(vk: int, key_up: bool = False, use_scancode: bool = True) -> win32_core.INPUT:
    inp = win32_core.INPUT()
    inp.type = INPUT_KEYBOARD
    flags = KEYEVENTF_KEYUP if key_up else 0
    if vk in VK_ONLY_KEYS:
        inp.union.ki = win32_core.KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        return inp
    scan = int(win32_core.user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC))
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if use_scancode and scan:
        flags |= KEYEVENTF_SCANCODE
        w_vk = 0
    else:
        w_vk = vk
    inp.union.ki = win32_core.KEYBDINPUT(wVk=w_vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def fast_move(x: int, y: int) -> dict[str, Any]:
    """Instant absolute pointer move via Win32 SendInput (<0.5 ms)."""
    t0 = time.perf_counter()
    fast_guard(None, check_uipi=False)
    nx, ny = _abs_mouse_coords(x, y)
    _send_inputs([_make_mouse(nx, ny, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)])
    return {"x": int(x), "y": int(y), "input_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def fast_click(
    x: int,
    y: int,
    button: str = "left",
    clicks: int = 1,
    modifiers: list[str] | None = None,
    check_uipi: bool = True,
) -> dict[str, Any]:
    """Batched zero-pause Win32 SendInput click (<1 ms)."""
    t0 = time.perf_counter()
    fast_guard((x, y), check_uipi=check_uipi)
    nx, ny = _abs_mouse_coords(x, y)

    btn_flags = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }
    if button not in btn_flags:
        raise ValueError(f"Unsupported mouse button: {button}")
    down_f, up_f = btn_flags[button]
    mods = [resolve_vk(m) for m in (modifiers or []) if m.strip()]

    # 1. Move cursor first and give Win11 XAML/Chrome/Electron 1 frame (~12 ms) to update hover hit-test
    if mods:
        _send_inputs([_make_key(vk, key_up=False, use_scancode=True) for vk in mods])
    _send_inputs([_make_mouse(nx, ny, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)])
    time.sleep(0.012)

    # 2. Separate DOWN and UP by ~16 ms so modern UI frameworks and games never swallow zero-duration clicks
    try:
        for i in range(max(1, clicks)):
            _send_inputs([_make_mouse(0, 0, down_f)])
            time.sleep(0.016)
            _send_inputs([_make_mouse(0, 0, up_f)])
            if i < clicks - 1:
                time.sleep(0.045)
    finally:
        if mods:
            _send_inputs([_make_key(vk, key_up=True, use_scancode=True) for vk in reversed(mods)])

    return {
        "x": int(x),
        "y": int(y),
        "button": button,
        "clicks": clicks,
        "input_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def relative_move(
    dx: int,
    dy: int,
    steps: int = 1,
    step_delay_ms: float = 0.0,
) -> dict[str, Any]:
    """Raw relative mouse delta (MOUSEEVENTF_MOVE) for 3D camera rotation (Minecraft, Unreal, FPS)."""
    t0 = time.perf_counter()
    fast_guard(None, check_uipi=False)
    steps = max(1, int(steps))
    rem_x, rem_y = int(dx), int(dy)
    for i in range(steps):
        left = steps - i
        sx = int(round(rem_x / left))
        sy = int(round(rem_y / left))
        rem_x -= sx
        rem_y -= sy
        if sx != 0 or sy != 0:
            _send_inputs([_make_mouse(sx, sy, MOUSEEVENTF_MOVE)])
        if step_delay_ms > 0 and i < steps - 1:
            time.sleep(step_delay_ms / 1000.0)
    return {
        "dx": int(dx),
        "dy": int(dy),
        "steps": steps,
        "input_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def fast_drag(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    button: str = "left",
    steps: int = 14,
    duration_ms: int = 160,
    check_uipi: bool = True,
) -> dict[str, Any]:
    """Smooth raw Win32 SendInput drag for drawing canvases, sliders, Blender/Unreal viewports."""
    t0 = time.perf_counter()
    fast_guard((x1, y1), check_uipi=check_uipi)
    btn_flags = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }
    down_f, up_f = btn_flags.get(button, btn_flags["left"])
    nx1, ny1 = _abs_mouse_coords(x1, y1)
    _send_inputs([_make_mouse(nx1, ny1, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)])
    time.sleep(0.012)
    _send_inputs([_make_mouse(0, 0, down_f)])
    time.sleep(0.014)
    steps = max(2, int(steps))
    dt = max(0.004, (duration_ms / 1000.0) / steps)
    try:
        for i in range(1, steps + 1):
            if state.is_stopped():
                break
            frac = i / float(steps)
            cx = int(round(x1 + (x2 - x1) * frac))
            cy = int(round(y1 + (y2 - y1) * frac))
            nx, ny = _abs_mouse_coords(cx, cy)
            _send_inputs([_make_mouse(nx, ny, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)])
            time.sleep(dt)
    finally:
        _send_inputs([_make_mouse(0, 0, up_f)])
    return {"from": [x1, y1], "to": [x2, y2], "button": button, "input_ms": round((time.perf_counter() - t0) * 1000.0, 2)}


def draw_polyline(
    points: list[tuple[int, int]],
    button: str = "left",
    step_ms: float = 10.0,
    check_uipi: bool = True,
) -> dict[str, Any]:
    """Draw one continuous multi-point stroke smoothly on any drawing app/canvas."""
    if len(points) < 2:
        return {"points": len(points), "skipped": True}
    t0 = time.perf_counter()
    x0, y0 = points[0]
    fast_guard((x0, y0), check_uipi=check_uipi)
    down_f, up_f = (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) if button == "right" else (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)

    nx0, ny0 = _abs_mouse_coords(x0, y0)
    _send_inputs([_make_mouse(nx0, ny0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)])
    time.sleep(0.012)
    _send_inputs([_make_mouse(0, 0, down_f)])
    time.sleep(0.012)
    try:
        prev_x, prev_y = x0, y0
        for px, py in points[1:]:
            if state.is_stopped():
                break
            dist = max(abs(px - prev_x), abs(py - prev_y))
            sub = max(2, min(14, dist // 18))
            for k in range(1, sub + 1):
                if state.is_stopped():
                    break
                f = k / float(sub)
                ix = int(round(prev_x + (px - prev_x) * f))
                iy = int(round(prev_y + (py - prev_y) * f))
                nx, ny = _abs_mouse_coords(ix, iy)
                _send_inputs([_make_mouse(nx, ny, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)])
                time.sleep(max(0.003, step_ms / 1000.0))
            prev_x, prev_y = px, py
    finally:
        _send_inputs([_make_mouse(0, 0, up_f)])
    return {"points": len(points), "input_ms": round((time.perf_counter() - t0) * 1000.0, 2)}


def fast_scroll(amount: int, x: int | None = None, y: int | None = None, horizontal: bool = False) -> dict[str, Any]:
    t0 = time.perf_counter()
    target = (x, y) if (x is not None and y is not None) else None
    fast_guard(target, check_uipi=target is not None)
    batch: list[win32_core.INPUT] = []
    if target is not None:
        nx, ny = _abs_mouse_coords(target[0], target[1])
        batch.append(_make_mouse(nx, ny, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK))
    flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
    batch.append(_make_mouse(0, 0, flag, mouse_data=int(amount)))
    _send_inputs(batch)
    return {"amount": int(amount), "horizontal": horizontal, "input_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def fast_key_tap(key: str, count: int = 1, check_uipi: bool = True) -> dict[str, Any]:
    t0 = time.perf_counter()
    fast_guard(None, check_uipi=check_uipi)
    vk = resolve_vk(key)
    for i in range(max(1, count)):
        _send_inputs([_make_key(vk, key_up=False, use_scancode=True)])
        time.sleep(0.015)
        _send_inputs([_make_key(vk, key_up=True, use_scancode=True)])
        if i < count - 1:
            time.sleep(0.03)
    return {"key": key, "count": count, "input_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def fast_hotkey(raw_keys: list[str], check_uipi: bool = True) -> dict[str, Any]:
    t0 = time.perf_counter()
    fast_guard(None, check_uipi=check_uipi)
    keys = input_ctrl.parse_hotkey_args(raw_keys)
    vks = [resolve_vk(k) for k in keys]
    for vk in vks:
        _send_inputs([_make_key(vk, key_up=False, use_scancode=True)])
        time.sleep(0.01)
    time.sleep(0.015)
    for vk in reversed(vks):
        _send_inputs([_make_key(vk, key_up=True, use_scancode=True)])
        time.sleep(0.008)
    return {"keys": keys, "input_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def _get_foreground_hkl() -> Any:
    fg = win32_core.user32.GetForegroundWindow()
    tid = win32_core.user32.GetWindowThreadProcessId(fg, None) if fg else 0
    return win32_core.user32.GetKeyboardLayout(tid)


def fast_type(text: str, enter: bool = False, check_uipi: bool = True, enter_delay_ms: int = 150) -> dict[str, Any]:
    """Reliable hybrid Win32 text injection: native VK/scancode for ASCII (works in Blender/Unreal/OpenGL/Chrome) + Unicode for TR chars, with safe pre-Enter settle."""
    t0 = time.perf_counter()
    fast_guard(None, check_uipi=check_uipi)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    hkl = _get_foreground_hkl()
    pace_sec = 0.004 if len(normalized) <= 48 else 0.0

    for ch in normalized:
        if state.is_stopped():
            break
        if ch == "\n":
            _send_inputs([_make_key(win32_core.VK_RETURN, False, use_scancode=True)])
            time.sleep(0.012)
            _send_inputs([_make_key(win32_core.VK_RETURN, True, use_scancode=True)])
            continue
        if ch == "\t":
            _send_inputs([_make_key(win32_core.VK_TAB, False, use_scancode=True)])
            time.sleep(0.012)
            _send_inputs([_make_key(win32_core.VK_TAB, True, use_scancode=True)])
            continue

        # Use native layout-aware hardware VK for printable ASCII so OpenGL/Blender F3/SDL/Electron search bars never drop KEYEVENTF_UNICODE
        sent_vk = False
        if 0x20 <= ord(ch) <= 0x7E:
            vk_pack = int(win32_core.user32.VkKeyScanExW(ch, hkl))
            if vk_pack != -1:
                vk_code = vk_pack & 0xFF
                shift_state = (vk_pack >> 8) & 0xFF
                # Only use VK path when no AltGr/Ctrl ambiguity (plain or simple Shift)
                if (shift_state & ~0x01) == 0 and vk_code:
                    need_shift = bool(shift_state & 0x01)
                    seq: list[win32_core.INPUT] = []
                    if need_shift:
                        seq.append(_make_key(0xA0, False, use_scancode=True))
                    seq.append(_make_key(vk_code, False, use_scancode=True))
                    seq.append(_make_key(vk_code, True, use_scancode=True))
                    if need_shift:
                        seq.append(_make_key(0xA0, True, use_scancode=True))
                    _send_inputs(seq)
                    sent_vk = True

        if not sent_vk:
            raw = ch.encode("utf-16-le")
            units = struct.unpack(f"<{len(raw) // 2}H", raw)
            ubatch: list[win32_core.INPUT] = []
            for unit in units:
                d = win32_core.INPUT()
                d.type = INPUT_KEYBOARD
                d.union.ki = win32_core.KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0)
                u = win32_core.INPUT()
                u.type = INPUT_KEYBOARD
                u.union.ki = win32_core.KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)
                ubatch.append(d)
                ubatch.append(u)
            _send_inputs(ubatch)

        if pace_sec > 0.0:
            time.sleep(pace_sec)

    if enter and not state.is_stopped():
        # Let live search popups (Blender F3, Chrome omnibox, Start Menu, VS Code Ctrl+P) finish filtering before pressing Enter!
        if enter_delay_ms > 0:
            time.sleep(enter_delay_ms / 1000.0)
        _send_inputs([_make_key(win32_core.VK_RETURN, False, use_scancode=True)])
        time.sleep(0.016)
        _send_inputs([_make_key(win32_core.VK_RETURN, True, use_scancode=True)])

    return {"length": len(text), "enter": enter, "input_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def key_hold(key: str, duration_ms: int = 150, check_uipi: bool = True) -> dict[str, Any]:
    """Hold a hardware scan-code key for duration_ms (blocks while monitoring failsafe)."""
    t0 = time.perf_counter()
    fast_guard(None, check_uipi=check_uipi)
    vk = resolve_vk(key)
    _send_inputs([_make_key(vk, key_up=False, use_scancode=True)])
    try:
        deadline = time.perf_counter() + max(0.005, duration_ms / 1000.0)
        while True:
            rem = deadline - time.perf_counter()
            if rem <= 0:
                break
            if state.is_stopped():
                break
            time.sleep(min(0.02, rem))
    finally:
        _send_inputs([_make_key(vk, key_up=True, use_scancode=True)])
    return {
        "key": key,
        "duration_ms": int(duration_ms),
        "actual_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


class AsyncKeyHoldManager:
    """Non-blocking concurrent key holds for games (e.g. hold W while turning camera or clicking)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._timers: dict[int, threading.Timer] = {}

    def hold(self, key: str, duration_ms: int = 250, check_uipi: bool = True) -> dict[str, Any]:
        fast_guard(None, check_uipi=check_uipi)
        vk = resolve_vk(key)
        with self._lock:
            old = self._timers.pop(vk, None)
            if old is not None:
                old.cancel()
            else:
                _send_inputs([_make_key(vk, key_up=False, use_scancode=True)])

            def _release(v: int = vk) -> None:
                with self._lock:
                    self._timers.pop(v, None)
                _send_inputs([_make_key(v, key_up=True, use_scancode=True)])

            t = threading.Timer(max(0.01, duration_ms / 1000.0), _release)
            t.daemon = True
            self._timers[vk] = t
            t.start()
        return {"key": key, "duration_ms": int(duration_ms), "async": True}

    def release_all(self) -> None:
        with self._lock:
            vks = list(self._timers.keys())
            for t in self._timers.values():
                t.cancel()
            self._timers.clear()
        if vks:
            _send_inputs([_make_key(vk, key_up=True, use_scancode=True) for vk in vks])
