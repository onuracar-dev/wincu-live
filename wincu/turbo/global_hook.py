"""Skydive-style global safety & hotkey watchers: Ctrl+Space, Double-Escape abort, physical mouse takeover."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import threading
import time
from typing import Callable

from .. import win32_core

VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_CONTROL = 0x11
VK_SHIFT = 0x10

win32_core.user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
win32_core.user32.GetAsyncKeyState.restype = ctypes.c_short


def _is_key_down(vk: int) -> bool:
    return bool(win32_core.user32.GetAsyncKeyState(vk) & 0x8000)


class SkydiveSafetyMonitor:
    """
    Lightweight 80 Hz Win32 AsyncKeyState + Cursor watcher (zero fragile WH_KEYBOARD_LL lag):
      - Ctrl + Space       -> toggle voice listening (like OpenAI Skydive)
      - Ctrl + Shift + Space -> toggle quick text input drawer
      - Double-tap Escape  -> instant emergency stop & release all held keys
      - Physical mouse jerk while agent is active -> instant human takeover abort
    """

    def __init__(
        self,
        on_toggle_voice: Callable[[], None] | None = None,
        on_toggle_text: Callable[[], None] | None = None,
        on_emergency_stop: Callable[[str], None] | None = None,
        mouse_takeover_px: float = 55.0,
    ) -> None:
        self.on_toggle_voice = on_toggle_voice
        self.on_toggle_text = on_toggle_text
        self.on_emergency_stop = on_emergency_stop
        self.mouse_takeover_px = mouse_takeover_px

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._agent_active = False
        self._expected_cursor: tuple[int, int] | None = None
        self._agent_move_grace_until = 0.0
        self._lock = threading.Lock()

    def set_agent_active(self, active: bool) -> None:
        with self._lock:
            self._agent_active = active
            self._expected_cursor = win32_core.get_cursor_pos() if active else None
            self._agent_move_grace_until = time.monotonic() + 0.25

    def notify_agent_cursor(self, x: int, y: int, grace_sec: float = 0.22) -> None:
        """Called right before/after agent moves or clicks so physical takeover ignores agent's own motion."""
        with self._lock:
            self._expected_cursor = (int(x), int(y))
            self._agent_move_grace_until = time.monotonic() + grace_sec

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def _run(self) -> None:
        prev_esc = False
        last_esc_press = 0.0
        prev_space_combo = False
        prev_shift_space_combo = False

        while not self._stop.is_set():
            now = time.monotonic()

            # 1. Double-Escape instant abort (within 450 ms)
            esc_down = _is_key_down(VK_ESCAPE)
            if esc_down and not prev_esc:
                if (now - last_esc_press) <= 0.45:
                    last_esc_press = 0.0
                    if self.on_emergency_stop is not None:
                        try:
                            self.on_emergency_stop("DOUBLE_ESCAPE")
                        except Exception:
                            pass
                else:
                    last_esc_press = now
            prev_esc = esc_down

            # 2. Ctrl+Space (voice) & Ctrl+Shift+Space (text drawer)
            ctrl = _is_key_down(VK_CONTROL)
            shift = _is_key_down(VK_SHIFT)
            space = _is_key_down(VK_SPACE)

            combo_text = ctrl and shift and space
            combo_voice = ctrl and (not shift) and space

            if combo_text and not prev_shift_space_combo:
                if self.on_toggle_text is not None:
                    try:
                        self.on_toggle_text()
                    except Exception:
                        pass
            elif combo_voice and not prev_space_combo:
                if self.on_toggle_voice is not None:
                    try:
                        self.on_toggle_voice()
                    except Exception:
                        pass

            prev_shift_space_combo = combo_text
            prev_space_combo = combo_voice

            # 3. Physical human mouse takeover check while agent is actively running
            with self._lock:
                active = self._agent_active
                exp = self._expected_cursor
                grace = self._agent_move_grace_until

            if active and now > grace:
                pos = win32_core.get_cursor_pos()
                if pos is not None:
                    if 0 <= pos[0] <= 2 and 0 <= pos[1] <= 2:
                        self.set_agent_active(False)
                        if self.on_emergency_stop is not None:
                            try:
                                self.on_emergency_stop("FAILSAFE_CORNER")
                            except Exception:
                                pass
                    elif exp is not None:
                        dist = math.hypot(pos[0] - exp[0], pos[1] - exp[1])
                        if dist >= self.mouse_takeover_px:
                            self.set_agent_active(False)
                            if self.on_emergency_stop is not None:
                                try:
                                    self.on_emergency_stop("MOUSE_TAKEOVER")
                                except Exception:
                                    pass
                        else:
                            with self._lock:
                                self._expected_cursor = pos

            time.sleep(0.012)  # ~83 Hz responsive loop
