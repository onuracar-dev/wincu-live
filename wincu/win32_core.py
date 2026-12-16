"""Low-level Win32 helpers: DPI awareness, UAC/UIPI detection, windows, focus, Unicode input, clipboard."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import struct
import time
from typing import Any

# Pointer-sized unsigned int (64-bit safe)
ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
try:
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
except Exception:
    dwmapi = None
try:
    shcore = ctypes.WinDLL("shcore", use_last_error=True)
except Exception:
    shcore = None


# ---- Structures ----

class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


# ---- Constants ----

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_RETURN = 0x0D
VK_TAB = 0x09
VK_MENU = 0x12  # Alt

SW_RESTORE = 9
SW_SHOWMAXIMIZED = 3
SW_SHOW = 5

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_POPUP = 0x80000000
DS_MODALFRAME = 0x00000080

DWMWA_CLOAKED = 14
DWMWA_EXTENDED_FRAME_BOUNDS = 9

DESKTOP_READOBJECTS = 0x0001
UOI_NAME = 2

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20
ERROR_ACCESS_DENIED = 5

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


# ---- Function prototypes (64-bit pointer safe) ----

user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND

user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL

user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL

user32.IsZoomed.argtypes = [wintypes.HWND]
user32.IsZoomed.restype = wintypes.BOOL

user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int

user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int

user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int

user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL

user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG

user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND

user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL

user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL

user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL

user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL

user32.WindowFromPoint.argtypes = [POINT]
user32.WindowFromPoint.restype = wintypes.HWND

user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND

user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.OpenInputDesktop.restype = wintypes.HANDLE

user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
user32.GetThreadDesktop.restype = wintypes.HANDLE

user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.CloseDesktop.restype = wintypes.BOOL

user32.GetUserObjectInformationW.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
user32.GetUserObjectInformationW.restype = wintypes.BOOL

user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL

user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL

user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL

user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = ctypes.c_void_p

user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p

kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p

kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p

kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL

kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.restype = ctypes.c_void_p

advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
advapi32.OpenProcessToken.restype = wintypes.BOOL

advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
advapi32.GetTokenInformation.restype = wintypes.BOOL

shell32.IsUserAnAdmin.argtypes = []
shell32.IsUserAnAdmin.restype = wintypes.BOOL


# ---- DPI Awareness ----

_DPI_MODE: str | None = None


def enable_dpi_awareness() -> str:
    """Enable Per-Monitor DPI Awareness v2 so coordinates match physical pixels 1:1."""
    global _DPI_MODE
    if _DPI_MODE is not None:
        return _DPI_MODE
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            _DPI_MODE = "per_monitor_v2"
            return _DPI_MODE
    except Exception:
        pass
    if shcore is not None:
        try:
            shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
            shcore.SetProcessDpiAwareness.restype = ctypes.c_long
            if shcore.SetProcessDpiAwareness(2) == 0:
                _DPI_MODE = "per_monitor_v1"
                return _DPI_MODE
        except Exception:
            pass
    try:
        user32.SetProcessDPIAware()
        _DPI_MODE = "system_aware"
        return _DPI_MODE
    except Exception:
        _DPI_MODE = "unaware"
        return _DPI_MODE


# ---- Security / UAC / UIPI Detection ----

def is_current_process_elevated() -> bool:
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def get_thread_desktop_name() -> str:
    """Return the desktop name attached to the current thread (e.g. 'Default' or an isolated desktop)."""
    hdesk = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
    if not hdesk:
        return "Unknown"
    buf = ctypes.create_unicode_buffer(256)
    needed = wintypes.DWORD(0)
    ok = user32.GetUserObjectInformationW(hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed))
    return buf.value if ok else "Unknown"


def check_input_desktop() -> dict[str, Any]:
    """Detect UAC Secure Desktop / Lock Screen OR an isolated/sandboxed thread desktop."""
    thread_desktop = get_thread_desktop_name()
    hdesk = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
    if not hdesk:
        err = ctypes.get_last_error()
        return {
            "accessible": False,
            "desktop": "Winlogon/SecureDesktop",
            "thread_desktop": thread_desktop,
            "win32_error": err,
            "likely_uac_or_lock": True,
            "isolated_desktop": False,
        }
    try:
        buf = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD(0)
        ok = user32.GetUserObjectInformationW(hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed))
        name = buf.value if ok else "Unknown"
        is_default = name.lower() == "default"
        isolated = is_default and (thread_desktop.lower() != name.lower())
        return {
            "accessible": is_default and not isolated,
            "desktop": name,
            "thread_desktop": thread_desktop,
            "win32_error": 0,
            "likely_uac_or_lock": not is_default,
            "isolated_desktop": isolated,
        }
    finally:
        user32.CloseDesktop(hdesk)


def is_pid_elevated(pid: int) -> bool | None:
    """Return True if process is elevated (or higher-privilege/protected), False if standard, None if unknown."""
    if not pid:
        return None
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not hproc:
        err = ctypes.get_last_error()
        if err == ERROR_ACCESS_DENIED:
            return True
        return None
    try:
        htoken = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(hproc, TOKEN_QUERY, ctypes.byref(htoken)):
            err = ctypes.get_last_error()
            if err == ERROR_ACCESS_DENIED:
                # Non-elevated process gets ACCESS_DENIED when opening an elevated process's token
                return True
            return None
        try:
            elevation = wintypes.DWORD(0)
            ret_len = wintypes.DWORD(0)
            if advapi32.GetTokenInformation(
                htoken,
                TOKEN_ELEVATION,
                ctypes.byref(elevation),
                ctypes.sizeof(elevation),
                ctypes.byref(ret_len),
            ):
                return bool(elevation.value)
            return None
        finally:
            kernel32.CloseHandle(htoken)
    finally:
        kernel32.CloseHandle(hproc)


def get_process_name(pid: int) -> str:
    if not pid:
        return ""
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not hproc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            path = buf.value
            return path.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(hproc)


# ---- Cursor & Screen Info ----

def get_cursor_pos() -> tuple[int, int] | None:
    pt = POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return None


def get_virtual_screen() -> dict[str, int]:
    return {
        "x": user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        "y": user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        "width": user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        "height": user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    }


def get_monitors() -> list[dict[str, Any]]:
    monitors: list[dict[str, Any]] = []
    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(RECT),
        wintypes.LPARAM,
    )

    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(RECT), MONITORENUMPROC, wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL

    def _callback(hmon, hdc, lprect, lparam):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            w = info.rcWork
            dpi_x = wintypes.UINT(96)
            dpi_y = wintypes.UINT(96)
            if shcore is not None:
                try:
                    shcore.GetDpiForMonitor.argtypes = [
                        wintypes.HMONITOR,
                        ctypes.c_int,
                        ctypes.POINTER(wintypes.UINT),
                        ctypes.POINTER(wintypes.UINT),
                    ]
                    shcore.GetDpiForMonitor.restype = ctypes.c_long
                    shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
                except Exception:
                    pass
            monitors.append(
                {
                    "index": len(monitors) + 1,
                    "device": info.szDevice,
                    "primary": bool(info.dwFlags & 1),
                    "rect": {
                        "x": int(r.left),
                        "y": int(r.top),
                        "width": int(r.right - r.left),
                        "height": int(r.bottom - r.top),
                    },
                    "work_area": {
                        "x": int(w.left),
                        "y": int(w.top),
                        "width": int(w.right - w.left),
                        "height": int(w.bottom - w.top),
                    },
                    "dpi": int(dpi_x.value),
                    "scale_percent": round(int(dpi_x.value) / 96.0 * 100),
                }
            )
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_callback), 0)
    return monitors


# ---- Windows Enumeration & Focus ----

def _is_window_cloaked(hwnd: int) -> bool:
    if dwmapi is None:
        return False
    try:
        cloaked = wintypes.DWORD(0)
        dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
        res = dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        return res == 0 and cloaked.value != 0
    except Exception:
        return False


def get_window_info(hwnd: int) -> dict[str, Any] | None:
    if not hwnd:
        return None
    length = user32.GetWindowTextLengthW(hwnd)
    title_buf = ctypes.create_unicode_buffer(max(length + 1, 1))
    user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
    title = title_buf.value

    cls_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls_buf, 256)
    class_name = cls_buf.value

    rect = RECT()
    got_rect = False
    if dwmapi is not None:
        try:
            dwmapi.DwmGetWindowAttribute.argtypes = [
                wintypes.HWND,
                wintypes.DWORD,
                ctypes.c_void_p,
                wintypes.DWORD,
            ]
            dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
            if (
                dwmapi.DwmGetWindowAttribute(
                    hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
                )
                == 0
            ):
                got_rect = True
        except Exception:
            pass
    if not got_rect:
        user32.GetWindowRect(hwnd, ctypes.byref(rect))

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    pid_int = int(pid.value)

    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    owner = user32.GetWindow(hwnd, 4)  # GW_OWNER = 4

    is_dialog = (
        class_name == "#32770"
        or bool(style & DS_MODALFRAME)
        or (bool(owner) and bool(style & WS_POPUP))
    )

    fg = user32.GetForegroundWindow() or 0
    width = int(rect.right - rect.left)
    height = int(rect.bottom - rect.top)

    return {
        "hwnd": int(hwnd),
        "title": title,
        "class": class_name,
        "process": get_process_name(pid_int),
        "pid": pid_int,
        "rect": {
            "x": int(rect.left),
            "y": int(rect.top),
            "width": width,
            "height": height,
        },
        "minimized": bool(user32.IsIconic(hwnd)),
        "maximized": bool(user32.IsZoomed(hwnd)),
        "foreground": bool(fg) and int(fg) == int(hwnd),
        "elevated": is_pid_elevated(pid_int),
        "is_dialog": is_dialog,
        "is_tool_window": bool(ex_style & WS_EX_TOOLWINDOW),
    }


def list_windows(include_all: bool = False, title_filter: str | None = None) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL

    flt = title_filter.lower() if title_filter else None

    def _cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if not include_all and _is_window_cloaked(hwnd):
            return True
        info = get_window_info(hwnd)
        if not info:
            return True
        if not include_all:
            if not info["title"].strip() and not info["is_dialog"]:
                return True
            if info["is_tool_window"] and not info["is_dialog"]:
                return True
            if info["rect"]["width"] <= 1 and info["rect"]["height"] <= 1 and not info["minimized"]:
                return True
        if flt:
            haystack = f"{info['title']} {info['process']} {info['class']}".lower()
            if flt not in haystack:
                return True
        windows.append(info)
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return windows


def find_window(query: str) -> dict[str, Any] | None:
    """Find a window by HWND (decimal or 0x...) or case-insensitive substring of title/process."""
    q = query.strip()
    # Direct HWND match
    if q.isdigit() or q.lower().startswith("0x"):
        try:
            hwnd = int(q, 0)
            if user32.IsWindowVisible(hwnd):
                return get_window_info(hwnd)
        except ValueError:
            pass

    wins = list_windows(include_all=False)
    ql = q.lower()
    # 1. Exact title match
    for w in wins:
        if w["title"].lower() == ql:
            return w
    # 2. Substring in title (prefer non-minimized)
    title_matches = [w for w in wins if ql in w["title"].lower()]
    if title_matches:
        non_min = [w for w in title_matches if not w["minimized"]]
        return non_min[0] if non_min else title_matches[0]
    # 3. Substring in process name
    proc_matches = [w for w in wins if ql in w["process"].lower()]
    if proc_matches:
        non_min = [w for w in proc_matches if not w["minimized"]]
        return non_min[0] if non_min else proc_matches[0]
    return None


def focus_window(hwnd: int, maximize: bool = False, restore: bool = False) -> bool:
    """Reliably bring a window to the foreground on Windows."""
    if user32.IsIconic(hwnd) or restore:
        user32.ShowWindow(hwnd, SW_RESTORE)
    if maximize:
        user32.ShowWindow(hwnd, SW_SHOWMAXIMIZED)

    if user32.SetForegroundWindow(hwnd):
        time.sleep(0.05)
        if user32.GetForegroundWindow() == hwnd:
            return True

    # AttachThreadInput workaround for Windows foreground lock
    fg = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)

    attached_fg = False
    attached_tgt = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
            attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
        user32.BringWindowToTop(hwnd)
        user32.ShowWindow(hwnd, SW_SHOWMAXIMIZED if maximize else SW_SHOW)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached_tgt:
            user32.AttachThreadInput(cur_tid, tgt_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)

    time.sleep(0.05)
    if user32.GetForegroundWindow() == hwnd:
        return True

    # Final fallback: brief Alt tap unlocks foreground switch
    send_vk(VK_MENU, key_up=False)
    send_vk(VK_MENU, key_up=True)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.05)
    return user32.GetForegroundWindow() == hwnd


def get_window_at_point(x: int, y: int) -> dict[str, Any] | None:
    pt = POINT(int(x), int(y))
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        return None
    root = user32.GetAncestor(hwnd, 2)  # GA_ROOT = 2
    return get_window_info(root or hwnd)


# ---- Unicode Keyboard Injection (Turkish & Any Layout Safe) ----

def send_vk(vk: int, key_up: bool = False) -> int:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = KEYBDINPUT(
        wVk=vk,
        wScan=0,
        dwFlags=KEYEVENTF_KEYUP if key_up else 0,
        time=0,
        dwExtraInfo=0,
    )
    return int(user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)))


def send_unicode_text(text: str, delay: float = 0.008) -> int:
    """Type arbitrary Unicode text via Win32 SendInput KEYEVENTF_UNICODE (100% TR-Q safe)."""
    # Normalize CRLF -> LF
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    sent_events = 0
    for ch in normalized:
        if ch == "\n":
            sent_events += send_vk(VK_RETURN, False)
            sent_events += send_vk(VK_RETURN, True)
        elif ch == "\t":
            sent_events += send_vk(VK_TAB, False)
            sent_events += send_vk(VK_TAB, True)
        else:
            # UTF-16LE supports BMP + surrogate pairs (emojis etc.)
            raw = ch.encode("utf-16-le")
            units = struct.unpack(f"<{len(raw) // 2}H", raw)
            inputs = (INPUT * (len(units) * 2))()
            idx = 0
            for unit in units:
                inputs[idx].type = INPUT_KEYBOARD
                inputs[idx].union.ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0)
                idx += 1
                inputs[idx].type = INPUT_KEYBOARD
                inputs[idx].union.ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)
                idx += 1
            sent_events += int(user32.SendInput(len(inputs), inputs, ctypes.sizeof(INPUT)))
        if delay > 0:
            time.sleep(delay)
    return sent_events


# ---- Clipboard (64-bit Win32 safe) ----

def get_clipboard_text() -> str:
    if not user32.OpenClipboard(None):
        raise RuntimeError("Could not open clipboard")
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> None:
    data = (text + "\x00").encode("utf-16-le")
    hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not hmem:
        raise RuntimeError("GlobalAlloc failed")
    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        kernel32.GlobalFree(hmem)
        raise RuntimeError("GlobalLock failed")
    try:
        ctypes.memmove(ptr, data, len(data))
    finally:
        kernel32.GlobalUnlock(hmem)

    if not user32.OpenClipboard(None):
        kernel32.GlobalFree(hmem)
        raise RuntimeError("Could not open clipboard")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
            kernel32.GlobalFree(hmem)
            raise RuntimeError("SetClipboardData failed")
        # Ownership of hmem transfers to OS on success
    finally:
        user32.CloseClipboard()
