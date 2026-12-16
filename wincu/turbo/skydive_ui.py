"""Skydive-style Floating Kinetic Dots UI + Click-Through On-Screen Target Overlay (PySide6 + Win32)."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import json
import math
from pathlib import Path
import threading
import time
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

from .. import state, win32_core
from . import action_dsl, dxgi_capture, gemini_live, global_hook, live_dom_uia, opencode_planner, router, vlm_client, voice_engine

# Win32 extended window styles for zero-focus-steal & true click-through overlay
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000

ROOT = Path(__file__).resolve().parent.parent.parent
SERVER_EXE = ROOT / "runtime" / "llama-vulkan" / "llama-server.exe"

MODEL_PRESETS: dict[str, dict[str, Any]] = {
    "G-LIVE": {
        "label": "G-LIVE",
        "backend": "gemini_live",
        "width": 960,
        "height": 540,
    },
    "HAIKU": {
        "label": "HAIKU",
        "backend": "opencode",
        "cloud_model": "claude-haiku-5-5",
        "width": 960,
        "height": 540,
    },
    "LUNA": {
        "label": "LUNA",
        "backend": "opencode",
        "cloud_model": "gpt-6-luna",
        "width": 800,
        "height": 450,
    },
    "0.8B": {
        "label": "0.8B",
        "backend": "local",
        "model": ROOT / "models" / "Holo-3.1-0.8B" / "Holo-3.1-0.8B.Q8_0.gguf",
        "fallback_model": ROOT / "models" / "Holo-3.1-0.8B" / "Holo-3.1-0.8B.Q4_K_M.gguf",
        "mmproj": ROOT / "models" / "Holo-3.1-0.8B" / "Holo-3.1-0.8B.mmproj-Q8_0.gguf",
        "width": 1280,
        "height": 720,
    },
    "4B": {
        "label": "4B",
        "backend": "local",
        "model": ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.Q4_K_M.gguf",
        "fallback_model": ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.Q4_K_M.gguf",
        "mmproj": ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.mmproj-Q8_0.gguf",
        "width": 960,
        "height": 540,
    },
}

MODEL_CYCLE = ["G-LIVE", "HAIKU", "LUNA", "0.8B", "4B"]
LANG_CYCLE = [("AUTO", None), ("TR", "tr"), ("EN", "en")]

_GROUNDER_SYSTEM_PROMPT = (
    'You are a precision UI visual grounder. Look carefully at the 1280x720 screenshot. '
    'Return ONLY JSON: {"action":"click","x":500,"y":300} with normalized 0..999 coordinates (0,0 top-left, 999,999 bottom-right). '
    'No explanation.'
)

_SESSION_LOG = ROOT / ".cu_state" / "skydive_session.log"


def _log_live(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        _SESSION_LOG.parent.mkdir(parents=True, exist_ok=True)
        with _SESSION_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def _apply_win32_exstyle(hwnd: int, add_flags: int = 0, remove_flags: int = 0) -> None:
    try:
        user32 = win32_core.user32
        cur = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new_val = (cur | add_flags) & ~remove_flags
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_val)
    except Exception:
        pass


@dataclass
class OverlayEffect:
    kind: str  # "click" | "box"
    x: int
    y: int
    w: int = 0
    h: int = 0
    label: str = ""
    color: tuple[int, int, int] = (16, 185, 129)
    created_t: float = 0.0
    duration: float = 0.65


class TargetOverlayWindow(QtWidgets.QWidget):
    """Full-screen 100% click-through translucent layer drawing Skydive-style action rings & element boxes."""

    def __init__(self) -> None:
        super().__init__(
            None,
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        screen = QtGui.QGuiApplication.primaryScreen()
        geo = screen.geometry() if screen else QtCore.QRect(0, 0, 1920, 1080)
        self.setGeometry(geo)
        self._origin_x = geo.x()
        self._origin_y = geo.y()
        self._effects: list[OverlayEffect] = []

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        _apply_win32_exstyle(
            int(self.winId()),
            add_flags=WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE,
        )

    def add_click(self, abs_x: int, abs_y: int, label: str = "", dry_run: bool = False) -> None:
        color = (245, 158, 11) if dry_run else (16, 185, 129)
        self._effects.append(
            OverlayEffect(
                kind="click",
                x=abs_x - self._origin_x,
                y=abs_y - self._origin_y,
                label=label,
                color=color,
                created_t=time.monotonic(),
                duration=0.72,
            )
        )
        if not self._timer.isActive():
            self._timer.start()
        self.show()
        self.update()

    def add_box(self, abs_x: int, abs_y: int, w: int, h: int, label: str = "", dry_run: bool = False) -> None:
        color = (245, 158, 11) if dry_run else (16, 185, 129)
        self._effects.append(
            OverlayEffect(
                kind="box",
                x=abs_x - self._origin_x,
                y=abs_y - self._origin_y,
                w=w,
                h=h,
                label=label,
                color=color,
                created_t=time.monotonic(),
                duration=0.78,
            )
        )
        if not self._timer.isActive():
            self._timer.start()
        self.show()
        self.update()

    def clear_now(self) -> None:
        self._effects.clear()
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        now = time.monotonic()
        self._effects = [e for e in self._effects if (now - e.created_t) < e.duration]
        if not self._effects:
            self._timer.stop()
            self.hide()
        else:
            self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        if not self._effects:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        now = time.monotonic()
        font = QtGui.QFont("Segoe UI", 9, QtGui.QFont.Weight.DemiBold)
        painter.setFont(font)

        for ef in self._effects:
            p = max(0.0, min(1.0, (now - ef.created_t) / ef.duration))
            ease_out = 1.0 - (1.0 - p) ** 3
            alpha = int(240 * (1.0 - p * p))
            r, g, b = ef.color

            if ef.kind == "click":
                cx, cy = float(ef.x), float(ef.y)
                # Expanding outer precision ring
                rad = 8.0 + 28.0 * ease_out
                pen = QtGui.QPen(QtGui.QColor(r, g, b, alpha), 2.0)
                painter.setPen(pen)
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)

                # Inner crisp dot + subtle crosshair
                painter.setBrush(QtGui.QColor(r, g, b, min(255, int(alpha * 1.1))))
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.drawEllipse(QtCore.QPointF(cx, cy), 3.5, 3.5)

                ch_pen = QtGui.QPen(QtGui.QColor(255, 255, 255, int(alpha * 0.7)), 1.2)
                painter.setPen(ch_pen)
                painter.drawLine(QtCore.QPointF(cx - 10, cy), QtCore.QPointF(cx - 5, cy))
                painter.drawLine(QtCore.QPointF(cx + 5, cy), QtCore.QPointF(cx + 10, cy))
                painter.drawLine(QtCore.QPointF(cx, cy - 10), QtCore.QPointF(cx, cy - 5))
                painter.drawLine(QtCore.QPointF(cx, cy + 5), QtCore.QPointF(cx, cy + 10))

                if ef.label:
                    fm = painter.fontMetrics()
                    tw = fm.horizontalAdvance(ef.label) + 14
                    th = fm.height() + 6
                    lx = cx + 14
                    ly = cy - th - 6
                    if ly < 8:
                        ly = cy + 14
                    painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, int(alpha * 0.22)), 1.0))
                    painter.setBrush(QtGui.QColor(15, 16, 20, int(alpha * 0.88)))
                    painter.drawRoundedRect(QtCore.QRectF(lx, ly, tw, th), 6.0, 6.0)
                    painter.setPen(QtGui.QColor(244, 244, 240, alpha))
                    painter.drawText(QtCore.QRectF(lx, ly, tw, th), QtCore.Qt.AlignmentFlag.AlignCenter, ef.label)

            elif ef.kind == "box":
                rect = QtCore.QRectF(ef.x, ef.y, max(6, ef.w), max(6, ef.h))
                painter.setPen(QtGui.QPen(QtGui.QColor(r, g, b, alpha), 2.0))
                painter.setBrush(QtGui.QColor(r, g, b, int(alpha * 0.10)))
                painter.drawRoundedRect(rect, 6.0, 6.0)
                if ef.label:
                    fm = painter.fontMetrics()
                    tw = fm.horizontalAdvance(ef.label) + 12
                    th = fm.height() + 6
                    ly = max(4.0, rect.top() - th - 4)
                    painter.setPen(QtCore.Qt.PenStyle.NoPen)
                    painter.setBrush(QtGui.QColor(15, 16, 20, int(alpha * 0.9)))
                    painter.drawRoundedRect(QtCore.QRectF(rect.left(), ly, tw, th), 5.0, 5.0)
                    painter.setPen(QtGui.QColor(244, 244, 240, alpha))
                    painter.drawText(QtCore.QRectF(rect.left(), ly, tw, th), QtCore.Qt.AlignmentFlag.AlignCenter, ef.label)


class KineticDotsWidget(QtWidgets.QWidget):
    """4 living Skydive kinetic dots with 60 FPS spring physics & audio-reactive voice capsules."""

    clicked = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(56, 26)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._state = "booting"  # booting | idle | listening | transcribing | thinking | acting | stopped
        self._audio_level = 0.0
        self._smooth_level = 0.0
        self._t0 = time.monotonic()

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._animate)
        self._timer.start()

    def set_state(self, st: str) -> None:
        self._state = st
        self.update()

    def set_audio_level(self, lvl: float) -> None:
        self._audio_level = max(0.0, min(1.0, float(lvl)))

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def _animate(self) -> None:
        # Fast attack, velvety release spring smoothing
        alpha = 0.42 if self._audio_level > self._smooth_level else 0.18
        self._smooth_level = self._smooth_level * (1.0 - alpha) + self._audio_level * alpha
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)

        t = time.monotonic() - self._t0
        w = self.width()
        h = self.height()
        cy = h / 2.0
        spacing = 10.5
        x0 = (w - spacing * 3.0) / 2.0

        # Studio anodized palette — warm ivory, amber voice, emerald action, crisp crimson stop
        palettes = {
            "booting": (164, 170, 182),
            "idle": (236, 234, 228),
            "listening": (245, 166, 35),       # warm studio amber
            "transcribing": (244, 246, 250),   # crisp alabaster
            "thinking": (244, 246, 250),       # crisp alabaster
            "acting": (24, 201, 140),          # precision emerald
            "stopped": (242, 82, 82),          # crisp crimson
        }
        base_r, base_g, base_b = palettes.get(self._state, (236, 234, 228))

        for i in range(4):
            cx = x0 + i * spacing
            phase = i * 0.78
            dy = 0.0
            rad = 2.7
            capsule_h = 0.0
            alpha = 240

            if self._state == "idle":
                breath = math.sin(t * 2.0 + phase)
                dy = breath * 0.9
                rad = 2.5 + 0.25 * breath
                alpha = 195
            elif self._state == "booting":
                wave = (math.sin(t * 5.0 - phase) + 1.0) * 0.5
                dy = -wave * 2.6
                rad = 2.3 + wave * 0.9
                alpha = int(115 + wave * 135)
            elif self._state == "listening":
                # Morph seamlessly from living dots into audio-reactive Skydive equalizer pills as user speaks
                center_gain = 1.32 if i in (1, 2) else 0.78
                ripple = 0.5 + 0.5 * math.sin(t * 10.5 + phase * 1.45)
                energy = self._smooth_level * center_gain
                rad = 2.6 + min(0.55, energy * 0.55)
                capsule_h = max(0.0, energy * (10.5 + ripple * 5.5))
                dy = math.sin(t * 4.2 + phase) * (1.2 if energy < 0.08 else 0.4)
                alpha = 252
            elif self._state in ("transcribing", "thinking"):
                wave = (math.sin(t * 8.2 - phase * 1.2) + 1.0) * 0.5
                dy = -wave * 3.8
                rad = 2.45 + wave * 1.15
                alpha = int(110 + wave * 145)
            elif self._state == "acting":
                pulse = (math.sin(t * 11.5 - phase * 1.1) + 1.0) * 0.5
                dy = -pulse * 3.0
                rad = 2.7 + pulse * 0.9
                alpha = 255
            elif self._state == "stopped":
                rad = 3.0
                alpha = 245

            # Soft ambient luminous halo on active states
            if self._state in ("listening", "acting", "stopped"):
                glow_r = rad + 3.4
                painter.setBrush(QtGui.QColor(base_r, base_g, base_b, 34))
                if capsule_h > 1.5:
                    painter.drawRoundedRect(
                        QtCore.QRectF(cx - glow_r, cy + dy - capsule_h / 2.0 - glow_r, glow_r * 2.0, capsule_h + glow_r * 2.0),
                        glow_r,
                        glow_r,
                    )
                else:
                    painter.drawEllipse(QtCore.QPointF(cx, cy + dy), glow_r, glow_r)

            painter.setBrush(QtGui.QColor(base_r, base_g, base_b, alpha))
            if capsule_h > 1.0:
                painter.drawRoundedRect(
                    QtCore.QRectF(cx - rad, cy + dy - capsule_h / 2.0 - rad, rad * 2.0, capsule_h + rad * 2.0),
                    rad,
                    rad,
                )
            else:
                painter.drawEllipse(QtCore.QPointF(cx, cy + dy), rad, rad)


class _UIBridge(QtCore.QObject):
    """Thread-safe Qt signal bridge from voice/agent/safety worker threads to GUI thread."""

    state_changed = QtCore.Signal(str, str)       # state, subtitle
    audio_level = QtCore.Signal(float)
    metrics_updated = QtCore.Signal(str)
    show_click_fx = QtCore.Signal(int, int, str, bool)
    show_box_fx = QtCore.Signal(int, int, int, int, str, bool)
    clear_overlay_fx = QtCore.Signal()
    quit_self_req = QtCore.Signal()
    toggle_voice_req = QtCore.Signal()
    toggle_text_req = QtCore.Signal()
    emergency_stop_req = QtCore.Signal(str)
    transcript_ready = QtCore.Signal(object)      # TranscriptResult


_NATIVE_JSON_SYSTEM_PROMPT = (
    "You are a fast Windows 11 desktop & game agent. The user speaks Turkish or English.\n"
    "You ALWAYS see the FULL screen screenshot. Coordinates x,y are normalized 0..999 (0,0 top-left; 999,999 bottom-right).\n"
    "Output ONLY ONE compact JSON object, no markdown, no extra text:\n"
    '  {"action":"click","x":500,"y":300}\n'
    '  {"action":"double_click","x":500,"y":300}\n'
    '  {"action":"right_click","x":500,"y":300}\n'
    '  {"action":"type","text":"hello","enter":true}\n'
    '  {"action":"press","key":"enter"}\n'
    '  {"action":"hotkey","keys":["ctrl","t"]}\n'
    '  {"action":"scroll","amount":-400}\n'
    '  {"action":"open_app","name":"chrome"}\n'
    '  {"action":"done"}\n'
    "Rules:\n"
    "- Never click the small dark floating dots pill at the top center.\n"
    "- If the user asks to open an app not visible as a big window, click its taskbar icon OR use open_app.\n"
    "- Once the requested action has clearly succeeded on screen, output {\"action\":\"done\"}."
)


class SkydivePillWindow(QtWidgets.QWidget):
    """Floating Skydive-style obsidian pill: minimal living dots at rest, sleek micro-bar on demand."""

    def __init__(
        self,
        initial_model: str = "G-LIVE",
        whisper_model: str = "base",
        port: int = 8081,
        dry_run: bool = False,
        planner_url: str | None = None,
        planner_model: str | None = None,
        planner_key: str | None = None,
        gemini_key: str | None = None,
        gemini_model: str | None = None,
        cdp_port: int = 9222,
        record_dir: Path | None = None,
        use_running_server: bool = False,
    ) -> None:
        super().__init__(
            None,
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool,
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self.port = port
        self.planner = opencode_planner.OpenCodePlanner(
            base_url=planner_url,
            model=planner_model,
            api_key=planner_key,
        )
        self.gemini_live = gemini_live.GeminiLiveEngine(
            api_key=gemini_key,
            model=gemini_model,
            video_width=960,
            video_height=540,
            video_fps=2.0,
            dry_run=dry_run,
            speaker_muted=False,
            planner=self.planner,
            cdp_port=cdp_port,
        )
        self._speaker_muted = False

        # Smart startup mode selection: G-LIVE if Gemini key exists -> HAIKU if OpenCode exists -> 4B local
        if initial_model not in MODEL_PRESETS:
            initial_model = "G-LIVE"
        if initial_model == "G-LIVE" and not self.gemini_live.is_configured:
            initial_model = "HAIKU" if self.planner.is_configured else "4B"
        elif MODEL_PRESETS[initial_model]["backend"] == "opencode" and not self.planner.is_configured:
            initial_model = "G-LIVE" if self.gemini_live.is_configured else "4B"

        self.active_model_key = initial_model
        self._lang_idx = 0  # AUTO | TR | EN
        self.route_mode = "visual"
        self.dry_run = dry_run
        self.cdp_port = cdp_port
        self.record_dir = record_dir
        self.use_running_server = use_running_server

        self._expanded = False
        self._text_open = False
        self._prev_fg_hwnd: int = 0
        self._drag_pos: QtCore.QPoint | None = None
        self._ui_state = "booting"
        self._pill_rect_cache: tuple[int, int, int, int] = (0, 0, 0, 0)
        self._collapse_timer = QtCore.QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.setInterval(200)
        self._collapse_timer.timeout.connect(self._do_collapse)

        self._server_mgr: vlm_client.LlamaServerManager | None = None
        self._running_local_key: str | None = None
        self._closing = False
        self._server_lock = threading.Lock()
        self._server_ready = False
        self._agent_cancel = threading.Event()
        self._agent_thread: threading.Thread | None = None

        self.overlay = TargetOverlayWindow()
        self.bridge = _UIBridge()
        self.voice = voice_engine.LocalVoiceEngine(whisper_model=whisper_model, language=None)
        self.voice.on_log = _log_live
        self.safety = global_hook.SkydiveSafetyMonitor(
            on_toggle_voice=self.bridge.toggle_voice_req.emit,
            on_toggle_text=self.bridge.toggle_text_req.emit,
            on_emergency_stop=self.bridge.emergency_stop_req.emit,
        )

        # Wire Gemini Live callbacks cleanly through Qt bridge
        self.gemini_live.on_state = self.bridge.state_changed.emit
        self.gemini_live.on_level = self.bridge.audio_level.emit
        self.gemini_live.on_metrics = self.bridge.metrics_updated.emit
        self.gemini_live.on_click_fx = self.bridge.show_click_fx.emit
        self.gemini_live.on_clear_overlay = self.bridge.clear_overlay_fx.emit
        self.gemini_live.on_notify_cursor = self.safety.notify_agent_cursor
        self.gemini_live.on_set_agent_active = self.safety.set_agent_active
        self.gemini_live.on_is_inside_pill = self._is_point_in_pill_cache
        self.gemini_live.on_quit_self = self.bridge.quit_self_req.emit
        self.gemini_live.on_log = _log_live

        if self.gemini_live.is_configured:
            _log_live(f"GEMINI LIVE READY (.cu_state/gemini.env loaded)")
        else:
            _log_live(f"GEMINI LIVE beklemede -> Key ekle: {gemini_live.DEFAULT_GEMINI_ENV}")
        if self.planner.is_configured:
            _log_live(f"OPENCODE GO READY: HAIKU / LUNA @ {self.planner.base_url}")

        self._build_ui()
        self._wire_signals()
        self._position_top_center()

        self.safety.start()
        # Only preload Whisper if not starting directly in zero-Whisper G-LIVE mode
        if self.active_model_key != "G-LIVE":
            self.voice.preload_async()
        self._launch_model_async(self.active_model_key)

    def _build_ui(self) -> None:
        self.setStyleSheet(
            """
            QLabel {
                color: #F2F0EC;
                font-family: 'Segoe UI Variable Text', 'Segoe UI';
                font-size: 11.5px;
            }
            QPushButton {
                background: rgba(255, 255, 255, 11);
                color: #D9D7D2;
                border: 1px solid rgba(255, 255, 255, 16);
                border-radius: 11px;
                padding: 0px 9px;
                min-height: 22px;
                max-height: 22px;
                font-family: 'Segoe UI Variable Text', 'Segoe UI';
                font-size: 10px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 24);
                border: 1px solid rgba(255, 255, 255, 34);
                color: #FFFFFF;
            }
            QPushButton:pressed {
                background: rgba(255, 255, 255, 16);
            }
            QPushButton[kind="icon"] {
                min-width: 24px;
                max-width: 24px;
                min-height: 24px;
                max-height: 24px;
                padding: 0px 0px 1px 0px;
                border-radius: 12px;
                font-size: 11px;
            }
            QPushButton[kind="live_ok"] {
                background: rgba(24, 201, 140, 26);
                border: 1px solid rgba(24, 201, 140, 88);
                color: #A7F3D0;
            }
            QPushButton[active="true"] {
                background: rgba(245, 166, 35, 42);
                border: 1px solid rgba(245, 166, 35, 140);
                color: #FDE68A;
            }
            QPushButton[danger="true"] {
                background: rgba(242, 82, 82, 32);
                border: 1px solid rgba(242, 82, 82, 95);
                color: #FCA5A5;
            }
            QPushButton[danger="true"]:hover {
                background: rgba(242, 82, 82, 68);
                border: 1px solid rgba(242, 82, 82, 175);
                color: #FFFFFF;
            }
            QLineEdit {
                background: rgba(255, 255, 255, 10);
                color: #F8FAFC;
                border: 1px solid rgba(255, 255, 255, 24);
                border-radius: 11px;
                padding: 5px 12px;
                font-family: 'Segoe UI Variable Text', 'Segoe UI';
                font-size: 12px;
                selection-background-color: rgba(245, 166, 35, 110);
            }
            QLineEdit:focus {
                background: rgba(255, 255, 255, 15);
                border: 1px solid rgba(245, 166, 35, 130);
            }
            """
        )

        # Outer padding reserves smooth non-clipped canvas for the multi-layer obsidian drop shadow
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(20, 13, 20, 19)
        outer.setSpacing(7)

        # Row 1: Living Kinetic Dots + Frosted Status + Segmented Skydive Micro-Controls
        row1 = QtWidgets.QHBoxLayout()
        row1.setContentsMargins(2, 0, 2, 0)
        row1.setSpacing(8)

        self.dots = KineticDotsWidget(self)
        self.dots.setToolTip("Tıkla: Mikrofonu aç/kapat (Ctrl+Space)")
        self.dots.clicked.connect(self._on_dots_clicked)
        row1.addWidget(self.dots)

        self.lbl_status = QtWidgets.QLabel(f"{self.active_model_key}…")
        self.lbl_status.setMaximumWidth(220)
        self.lbl_status.setStyleSheet(
            "color: rgba(242, 240, 236, 232); font-size: 11.5px; font-weight: 500; letter-spacing: 0.1px;"
        )
        row1.addWidget(self.lbl_status)

        self.lbl_ms = QtWidgets.QLabel("")
        self.lbl_ms.setStyleSheet(
            "color: rgba(182, 188, 198, 220); font-family: 'Cascadia Mono', 'Consolas'; font-size: 9.5px; "
            "background: rgba(255, 255, 255, 11); border: 1px solid rgba(255, 255, 255, 16); "
            "border-radius: 9px; padding: 2px 7px;"
        )
        self.lbl_ms.hide()
        row1.addWidget(self.lbl_ms)

        # Controls container (decluttered Skydive strip shown cleanly on hover / drawer)
        self.controls_box = QtWidgets.QWidget(self)
        cl = QtWidgets.QHBoxLayout(self.controls_box)
        cl.setContentsMargins(2, 0, 0, 0)
        cl.setSpacing(5)

        sep = QtWidgets.QFrame(self.controls_box)
        sep.setFrameShape(QtWidgets.QFrame.Shape.VLine)
        sep.setFixedSize(1, 14)
        sep.setStyleSheet("background: rgba(255, 255, 255, 22); border: none;")
        cl.addWidget(sep)

        self.btn_model = QtWidgets.QPushButton(self.active_model_key)
        self.btn_model.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_model.setToolTip("Mod değiştir: G-LIVE (Canlı Ses+Video + 0.8B Sniper) → HAIKU → LUNA → 0.8B → 4B")
        self.btn_model.clicked.connect(self._toggle_model)
        cl.addWidget(self.btn_model)

        self.btn_spk = QtWidgets.QPushButton("SPK")
        self.btn_spk.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_spk.setToolTip("Gemini Live sesli yanıtı aç/kapat (SPK / MUTE)")
        self.btn_spk.clicked.connect(self._toggle_speaker)
        cl.addWidget(self.btn_spk)

        self.btn_lang = QtWidgets.QPushButton("AUTO")
        self.btn_lang.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_lang.setToolTip("Whisper ses dili (HAIKU/LUNA/Lokal): AUTO → TR → EN")
        self.btn_lang.clicked.connect(self._toggle_lang)
        cl.addWidget(self.btn_lang)

        self.btn_route = QtWidgets.QPushButton("VIS")
        self.btn_route.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_route.setToolTip("VIS (Tam ekran DXGI) ↔ CDP (Chrome DOM + DXGI)")
        self.btn_route.clicked.connect(self._toggle_route)
        cl.addWidget(self.btn_route)

        self.btn_vad = QtWidgets.QPushButton("PTT")
        self.btn_vad.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_vad.setToolTip("PTT (Ctrl+Space) ↔ VAD (Eller serbest)")
        self.btn_vad.clicked.connect(self._toggle_vad)
        cl.addWidget(self.btn_vad)

        self.btn_dry = QtWidgets.QPushButton("DRY" if self.dry_run else "LIVE")
        self.btn_dry.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_dry.setToolTip("LIVE: gerçek kontrol · DRY: sadece hedef halkası önizleme")
        self.btn_dry.setProperty("active", self.dry_run)
        self.btn_dry.setProperty("kind", "" if self.dry_run else "live_ok")
        self.btn_dry.clicked.connect(self._toggle_dry)
        cl.addWidget(self.btn_dry)

        self.btn_text = QtWidgets.QPushButton("✎")
        self.btn_text.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_text.setProperty("kind", "icon")
        self.btn_text.setToolTip("Yazılı komut aç (Ctrl+Shift+Space)")
        self.btn_text.clicked.connect(self._toggle_text_drawer)
        cl.addWidget(self.btn_text)

        self.btn_stop = QtWidgets.QPushButton("■")
        self.btn_stop.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_stop.setProperty("kind", "icon")
        self.btn_stop.setProperty("danger", True)
        self.btn_stop.setToolTip("Acil durdur (veya 2× Esc / fareyi oynat)")
        self.btn_stop.clicked.connect(lambda: self._handle_emergency_stop("BUTTON_STOP"))
        cl.addWidget(self.btn_stop)

        self.btn_close = QtWidgets.QPushButton("×")
        self.btn_close.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_close.setProperty("kind", "icon")
        self.btn_close.setToolTip("Skydive Turbo'yu kapat")
        self.btn_close.clicked.connect(self._quit_app)
        cl.addWidget(self.btn_close)

        row1.addWidget(self.controls_box)
        outer.addLayout(row1)

        # Row 2: Sleek inline command bar (Ctrl+Shift+Space or ✎)
        self.txt_input = QtWidgets.QLineEdit(self)
        self.txt_input.setMinimumWidth(340)
        self.txt_input.setPlaceholderText("Komut yaz (çoklu görev verebilirsin)… · Enter / Esc")
        self.txt_input.returnPressed.connect(self._submit_text_command)
        self.txt_input.hide()
        outer.addWidget(self.txt_input)

        self._sync_mode_buttons()
        self._refresh_layout_mode()

    def _sync_mode_buttons(self) -> None:
        """Keep dock razor-clean: hide Whisper/CDP/PTT dev toggles when running native G-LIVE."""
        is_live = (self.active_model_key == "G-LIVE")
        self.btn_spk.setVisible(is_live)
        self.btn_lang.setVisible(not is_live)
        self.btn_route.setVisible(not is_live)
        self.btn_vad.setVisible(not is_live)

    def _wire_signals(self) -> None:
        self.bridge.state_changed.connect(self._apply_ui_state)
        self.bridge.audio_level.connect(self.dots.set_audio_level)
        self.bridge.metrics_updated.connect(self._apply_metrics)
        self.bridge.show_click_fx.connect(self.overlay.add_click)
        self.bridge.show_box_fx.connect(self.overlay.add_box)
        self.bridge.clear_overlay_fx.connect(self.overlay.clear_now)
        self.bridge.quit_self_req.connect(self._quit_app)
        self.bridge.toggle_voice_req.connect(self._on_dots_clicked)
        self.bridge.toggle_text_req.connect(self._toggle_text_drawer)
        self.bridge.emergency_stop_req.connect(self._handle_emergency_stop)
        self.bridge.transcript_ready.connect(self._on_transcript)

        self.voice.on_level = self.bridge.audio_level.emit
        self.voice.on_state = lambda st: self.bridge.state_changed.emit(
            st,
            "Dinliyorum…" if st == "listening" else ("Çözüyorum…" if st == "transcribing" else "Hazır · Ctrl+Space"),
        )
        self.voice.on_transcript = self.bridge.transcript_ready.emit

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        _apply_win32_exstyle(
            int(self.winId()),
            add_flags=WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE,
        )

    def _position_top_center(self) -> None:
        self.adjustSize()
        screen = QtGui.QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1920, 1040)
        x = avail.x() + (avail.width() - self.width()) // 2
        y = avail.y() + 2  # Visible capsule starts +7px down inside shadow canvas -> crisp y=9 top notch
        self.move(x, y)

    def _recenter_keeping_anchor(self) -> None:
        cx = self.x() + self.width() // 2
        top = self.y()
        bottom = self.y() + self.height()
        self.adjustSize()
        screen = QtGui.QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1920, 1040)
        nx = max(avail.x() + 2, min(avail.right() - self.width() - 2, cx - self.width() // 2))
        if (top + bottom) // 2 < avail.y() + avail.height() // 2:
            ny = max(avail.y() + 1, min(avail.bottom() - self.height() - 2, top))
        else:
            ny = max(avail.y() + 1, min(avail.bottom() - self.height() - 2, bottom - self.height()))
        self.move(nx, ny)

    def _refresh_layout_mode(self) -> None:
        show_controls = self._expanded or self._text_open
        show_status = show_controls or self._ui_state in ("booting", "listening", "transcribing", "thinking", "acting", "stopped")
        self.controls_box.setVisible(show_controls)
        self.lbl_status.setVisible(show_status)
        self.txt_input.setVisible(self._text_open)
        self._recenter_keeping_anchor()

    def _do_collapse(self) -> None:
        if not self._text_open and not self.underMouse():
            self._expanded = False
            self._refresh_layout_mode()

    def enterEvent(self, event: QtCore.QEvent) -> None:
        self._collapse_timer.stop()
        if not self._expanded:
            self._expanded = True
            self._refresh_layout_mode()
        super().enterEvent(event)

    def leaveEvent(self, event: QtCore.QEvent) -> None:
        if not self._text_open:
            self._collapse_timer.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._drag_pos is not None and (event.buttons() & QtCore.Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == QtCore.Qt.Key.Key_Escape and self._text_open:
            self._close_text_drawer(restore_focus=True)
            return
        super().keyPressEvent(event)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)

        # Inner obsidian glass capsule inside soft ambient elevation shadow margins
        pill = QtCore.QRectF(self.rect().adjusted(12, 7, -12, -13))
        radius = min(pill.height() / 2.0, 21.0) if not self._text_open else 18.0

        # 1. Multi-layer soft ambient drop shadow (macOS Dynamic Island / Skydive depth)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        for spread, dy, alpha in ((7.0, 5.0, 14), (4.0, 3.0, 28), (1.5, 1.5, 48)):
            srect = pill.adjusted(-spread, -spread + dy, spread, spread + dy)
            painter.setBrush(QtGui.QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(srect, radius + spread * 0.65, radius + spread * 0.65)

        # 2. Machined anodized obsidian vertical gradient fill
        body_grad = QtGui.QLinearGradient(pill.left(), pill.top(), pill.left(), pill.bottom())
        body_grad.setColorAt(0.0, QtGui.QColor(29, 31, 39, 245))
        body_grad.setColorAt(0.45, QtGui.QColor(17, 19, 24, 246))
        body_grad.setColorAt(1.0, QtGui.QColor(11, 12, 16, 248))
        painter.setBrush(body_grad)
        painter.drawRoundedRect(pill, radius, radius)

        # 3. Subtle state-reactive radial aura tucked softly behind the 4 kinetic dots
        aura_colors = {
            "listening": QtGui.QColor(245, 166, 35, 38),
            "thinking": QtGui.QColor(226, 232, 240, 22),
            "acting": QtGui.QColor(24, 201, 140, 42),
            "stopped": QtGui.QColor(242, 82, 82, 42),
        }
        aura = aura_colors.get(self._ui_state)
        if aura is not None:
            painter.save()
            clip_path = QtGui.QPainterPath()
            clip_path.addRoundedRect(pill, radius, radius)
            painter.setClipPath(clip_path)
            cx = pill.left() + 38.0
            cy = pill.top() + 20.0
            rgrad = QtGui.QRadialGradient(cx, cy, 52.0)
            rgrad.setColorAt(0.0, aura)
            rgrad.setColorAt(1.0, QtGui.QColor(aura.red(), aura.green(), aura.blue(), 0))
            painter.setBrush(rgrad)
            painter.drawEllipse(QtCore.QPointF(cx, cy), 52.0, 34.0)
            painter.restore()

        # 4. Razor-thin top glass specular rim highlight
        spec_rect = pill.adjusted(1.0, 1.0, -1.0, -1.0)
        spec_grad = QtGui.QLinearGradient(spec_rect.left(), spec_rect.top(), spec_rect.right(), spec_rect.top())
        spec_grad.setColorAt(0.0, QtGui.QColor(255, 255, 255, 6))
        spec_grad.setColorAt(0.25, QtGui.QColor(255, 255, 255, 42))
        spec_grad.setColorAt(0.75, QtGui.QColor(255, 255, 255, 42))
        spec_grad.setColorAt(1.0, QtGui.QColor(255, 255, 255, 6))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.setPen(QtGui.QPen(QtGui.QBrush(spec_grad), 1.0))
        painter.drawRoundedRect(spec_rect, max(1.0, radius - 1.0), max(1.0, radius - 1.0))

        # 5. Crisp state-aware outer hairline rim
        border_col = {
            "listening": QtGui.QColor(245, 166, 35, 118),
            "thinking": QtGui.QColor(226, 232, 240, 72),
            "acting": QtGui.QColor(24, 201, 140, 128),
            "stopped": QtGui.QColor(242, 82, 82, 145),
        }.get(self._ui_state, QtGui.QColor(255, 255, 255, 30))
        painter.setPen(QtGui.QPen(border_col, 1.0))
        painter.drawRoundedRect(pill, radius, radius)

    # ---- Model Server Management ----

    def _update_pill_rect_cache(self) -> None:
        g = self.frameGeometry()
        # Match visible obsidian capsule bounds (excluding transparent drop-shadow margin)
        self._pill_rect_cache = (g.left() + 8, g.top() + 3, g.right() - 8, g.bottom() - 9)

    def _is_point_in_pill_cache(self, sx: int, sy: int) -> bool:
        x1, y1, x2, y2 = self._pill_rect_cache
        return x1 <= sx <= x2 and y1 <= sy <= y2

    def moveEvent(self, event: QtGui.QMoveEvent) -> None:
        super().moveEvent(event)
        self._update_pill_rect_cache()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_pill_rect_cache()

    def _launch_model_async(self, key: str) -> None:
        self._server_ready = False
        preset = MODEL_PRESETS[key]
        is_live = (preset["backend"] == "gemini_live")
        self._sync_mode_buttons()

        # Always stop any previous Gemini Live session cleanly before switching
        if self.gemini_live.is_running:
            self.gemini_live.stop()

        if is_live:
            def _start_live() -> None:
                self.gemini_live.dry_run = self.dry_run
                ok = self.gemini_live.start()
                self._server_ready = ok

            def _warm_local_sniper() -> None:
                """Warm RX 6700 XT Holo-3.1-0.8B Vulkan sniper (~1 GB VRAM, ~450 ms) in background without blocking G-LIVE."""
                with self._server_lock:
                    if self.active_model_key != "G-LIVE":
                        return
                    # Reuse already-running 0.8B server instantly (0 ms reload)
                    if self._server_mgr is not None and self._running_local_key == "0.8B":
                        self.gemini_live.set_sniper_url(f"http://127.0.0.1:{self.port}/v1")
                        _log_live(f"SNIPER REUSED: local Holo-3.1-0.8B Vulkan on :{self.port}")
                        return
                    if self.use_running_server:
                        cli = vlm_client.VLMClient(base_url=f"http://127.0.0.1:{self.port}/v1")
                        healthy = cli.health()
                        cli.close()
                        if healthy:
                            self.gemini_live.set_sniper_url(f"http://127.0.0.1:{self.port}/v1")
                            _log_live(f"SNIPER ATTACHED: existing local VLM on :{self.port}")
                            return
                    if self._server_mgr is not None:
                        self._server_mgr.stop()
                        self._server_mgr = None
                        self._running_local_key = None

                    sp = MODEL_PRESETS["0.8B"]
                    m_path = sp["model"] if sp["model"].exists() else sp["fallback_model"]
                    mm_path = sp["mmproj"]
                    if not SERVER_EXE.exists() or not m_path.exists():
                        _log_live("SNIPER INFO: local 0.8B not found -> smart_click will use UIA + Haiku fallback")
                        return
                    try:
                        _log_live(f"SNIPER warming local 0.8B ({m_path.name}, ctx=2048) on :{self.port} ...")
                        mgr = vlm_client.LlamaServerManager(
                            server_exe=SERVER_EXE,
                            model_path=m_path,
                            mmproj_path=mm_path,
                            port=self.port,
                            ctx_size=2048,
                            gpu_layers=99,
                            flash_attn="on",
                        )
                        mgr.start(wait_timeout=90.0, log_path=ROOT / ".cu_state" / "skydive_sniper_0.8B.log")
                        if self._closing or self.active_model_key != "G-LIVE":
                            mgr.stop()
                            return
                        self._server_mgr = mgr
                        self._running_local_key = "0.8B"
                        self.gemini_live.set_sniper_url(f"http://127.0.0.1:{self.port}/v1")
                        _log_live(f"SNIPER READY: local Holo-3.1-0.8B Vulkan on http://127.0.0.1:{self.port}/v1 (~450ms)")
                    except Exception as exc:
                        _log_live(f"SNIPER WARN (local 0.8B unavailable, using UIA+Haiku fallback): {exc}")

            threading.Thread(target=_start_live, daemon=True).start()
            threading.Thread(target=_warm_local_sniper, daemon=True).start()
            return

        # Preload Whisper lazily if user switched away from G-LIVE
        self.voice.preload_async()

        # Direct-Vision OpenCode Go cloud models need ZERO local llama-server (instant start, 0 GB VRAM!)
        if preset["backend"] == "opencode":
            def _cloud_ready() -> None:
                with self._server_lock:
                    if self._server_mgr is not None:
                        self._server_mgr.stop()
                        self._server_mgr = None
                        self._running_local_key = None
                if self.planner.is_configured:
                    self._server_ready = True
                    _log_live(f"MODE READY: {key} ({preset['cloud_model']} Direct Vision {preset['width']}x{preset['height']}, 0 GB VRAM)")
                    self.bridge.state_changed.emit("idle", f"{key} hazır · Ctrl+Space")
                else:
                    self._server_ready = False
                    self.bridge.state_changed.emit("stopped", "OpenCode API key eksik")

            threading.Thread(target=_cloud_ready, daemon=True).start()
            return

        self.bridge.state_changed.emit("booting", f"{key} başlatılıyor…")

        def _worker() -> None:
            with self._server_lock:
                # Reuse already-warmed local server if same model (e.g. G-LIVE -> 0.8B instant switch!)
                if self._server_mgr is not None and self._running_local_key == key:
                    self._server_ready = True
                    _log_live(f"SERVER REUSED ({key} lokal) on http://127.0.0.1:{self.port}/v1")
                    self.bridge.state_changed.emit("idle", f"{key} hazır · Ctrl+Space")
                    return

                if self._server_mgr is not None:
                    self._server_mgr.stop()
                    self._server_mgr = None
                    self._running_local_key = None

                if self.use_running_server:
                    cli = vlm_client.VLMClient(base_url=f"http://127.0.0.1:{self.port}/v1")
                    ok = cli.health()
                    cli.close()
                    self._server_ready = ok
                    if ok:
                        self.bridge.state_changed.emit("idle", f"Bağlandı (:{self.port}) · Ctrl+Space")
                    else:
                        self.bridge.state_changed.emit("stopped", f"Port {self.port} yanıt vermiyor")
                    return

                m_path = preset["model"] if preset["model"].exists() else preset["fallback_model"]
                mm_path = preset["mmproj"]
                if not m_path.exists():
                    self.bridge.state_changed.emit("stopped", f"{key} modeli bulunamadı")
                    return
                try:
                    _log_live(f"SERVER starting {key} ({m_path.name}, {preset['width']}x{preset['height']}) on :{self.port} ...")
                    mgr = vlm_client.LlamaServerManager(
                        server_exe=SERVER_EXE,
                        model_path=m_path,
                        mmproj_path=mm_path,
                        port=self.port,
                        ctx_size=4096,
                        gpu_layers=99,
                        flash_attn="on",
                    )
                    mgr.start(wait_timeout=120.0, log_path=ROOT / ".cu_state" / f"skydive_{key}.log")
                    self._server_mgr = mgr
                    self._running_local_key = key
                    self._server_ready = True
                    _log_live(f"SERVER READY ({key} lokal) on http://127.0.0.1:{self.port}/v1")
                    self.bridge.state_changed.emit("idle", f"{key} hazır · Ctrl+Space")
                except Exception as exc:
                    self._server_ready = False
                    _log_live(f"SERVER ERROR ({key}): {exc}")
                    self.bridge.state_changed.emit("stopped", f"Sunucu hatası: {str(exc)[:42]}")

        threading.Thread(target=_worker, daemon=True).start()

    # ---- UI Actions & Toggles ----

    def _apply_ui_state(self, st: str, subtitle: str) -> None:
        self._ui_state = st
        self.dots.set_state(st)
        if subtitle:
            self.lbl_status.setText(subtitle[:46] + ("…" if len(subtitle) > 46 else ""))
        self._refresh_layout_mode()
        self.update()

    def _apply_metrics(self, text: str) -> None:
        if text:
            self.lbl_ms.setText(text)
            self.lbl_ms.show()
        else:
            self.lbl_ms.hide()
        self._recenter_keeping_anchor()

    def _toggle_model(self) -> None:
        self._cancel_agent()
        avail = []
        for k in MODEL_CYCLE:
            b = MODEL_PRESETS[k]["backend"]
            if b == "local":
                avail.append(k)
            elif b == "opencode" and self.planner.is_configured:
                avail.append(k)
            elif b == "gemini_live" and self.gemini_live.is_configured:
                avail.append(k)
        cur_i = avail.index(self.active_model_key) if self.active_model_key in avail else 0
        self.active_model_key = avail[(cur_i + 1) % len(avail)]
        self.btn_model.setText(self.active_model_key)
        self.use_running_server = False
        self._launch_model_async(self.active_model_key)

    def _toggle_speaker(self) -> None:
        self._speaker_muted = not self._speaker_muted
        self.gemini_live.set_speaker_muted(self._speaker_muted)
        self.btn_spk.setText("MUTE" if self._speaker_muted else "SPK")
        self.btn_spk.setProperty("active", self._speaker_muted)
        self.btn_spk.style().polish(self.btn_spk)

    def _toggle_lang(self) -> None:
        self._lang_idx = (self._lang_idx + 1) % len(LANG_CYCLE)
        label, code = LANG_CYCLE[self._lang_idx]
        self.voice.language = code
        self.btn_lang.setText(label)
        self.btn_lang.setProperty("active", code is not None)
        self.btn_lang.style().polish(self.btn_lang)
        _log_live(f"STT language set to {label} ({code})")

    def _toggle_route(self) -> None:
        self.route_mode = "hybrid" if self.route_mode == "visual" else "visual"
        self.btn_route.setText("CDP" if self.route_mode == "hybrid" else "VIS")
        _log_live(f"ROUTE switched to {self.route_mode}")

    def _quit_app(self) -> None:
        _log_live("USER clicked close button -> shutting down cleanly.")
        self.close()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.quit()

    def _toggle_vad(self) -> None:
        hf = not self.voice.is_hands_free
        self.voice.set_hands_free(hf)
        self.btn_vad.setText("VAD" if hf else "PTT")
        self.btn_vad.setProperty("active", hf)
        self.btn_vad.style().polish(self.btn_vad)

    def _toggle_dry(self) -> None:
        self.dry_run = not self.dry_run
        self.gemini_live.dry_run = self.dry_run
        self.btn_dry.setText("DRY" if self.dry_run else "LIVE")
        self.btn_dry.setProperty("active", self.dry_run)
        self.btn_dry.setProperty("kind", "" if self.dry_run else "live_ok")
        self.btn_dry.style().polish(self.btn_dry)

    def _toggle_text_drawer(self) -> None:
        if self._text_open:
            self._close_text_drawer(restore_focus=True)
        else:
            self._prev_fg_hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
            self._text_open = True
            self._expanded = True
            _apply_win32_exstyle(int(self.winId()), remove_flags=WS_EX_NOACTIVATE)
            self._refresh_layout_mode()
            self.activateWindow()
            self.txt_input.setFocus()
            self.txt_input.selectAll()

    def _close_text_drawer(self, restore_focus: bool = False) -> None:
        self._text_open = False
        self._expanded = False
        self.txt_input.clear()
        _apply_win32_exstyle(int(self.winId()), add_flags=WS_EX_NOACTIVATE)
        self._refresh_layout_mode()
        if restore_focus and self._prev_fg_hwnd and self._prev_fg_hwnd != int(self.winId()):
            try:
                win32_core.focus_window(self._prev_fg_hwnd)
            except Exception:
                pass

    def _submit_text_command(self) -> None:
        cmd = self.txt_input.text().strip()
        self._close_text_drawer(restore_focus=True)
        if cmd:
            if self.active_model_key == "G-LIVE" and self.gemini_live.is_running:
                QtCore.QTimer.singleShot(45, lambda c=cmd: self.gemini_live.send_text(c))
            else:
                QtCore.QTimer.singleShot(45, lambda c=cmd: self._dispatch_goal(c))

    def _on_dots_clicked(self) -> None:
        if self.active_model_key == "G-LIVE":
            if not self.gemini_live.is_running:
                self._launch_model_async("G-LIVE")
            else:
                self.gemini_live.set_mic_enabled(not self.gemini_live.mic_enabled)
            return
        if not self._server_ready:
            return
        if self._agent_thread is not None and self._agent_thread.is_alive():
            self._cancel_agent()
        if self.voice.is_recording and not self.voice.is_hands_free:
            self.voice.stop_utterance()
        else:
            self.voice.start_utterance(auto_endpoint=True)

    def _on_transcript(self, res: voice_engine.TranscriptResult) -> None:
        if res.error:
            _log_live(f"VOICE ERROR: {res.error}")
            self.bridge.state_changed.emit("stopped", res.error[:44])
            QtCore.QTimer.singleShot(1800, lambda: self.bridge.state_changed.emit("idle", f"{self.active_model_key} hazır"))
            return
        txt = (res.text or "").strip()
        if not txt:
            _log_live("VOICE empty transcript -> idle")
            self.bridge.state_changed.emit("idle", f"{self.active_model_key} hazır")
            return

        _log_live(f"VOICE ({res.language}, {res.audio_sec}s, STT {res.stt_ms:.0f}ms): \"{txt}\"")

        # Instant spoken stop keywords
        low = txt.lower().strip(".!?, ")
        if low in ("dur", "iptal", "stop", "cancel", "bırak"):
            self._handle_emergency_stop("VOICE_STOP")
            return

        self.bridge.metrics_updated.emit(f"STT {res.stt_ms:.0f}ms")
        self._dispatch_goal(txt)

    def _cancel_agent(self) -> None:
        self._agent_cancel.set()
        self.gemini_live.cancel_active_task()
        self.safety.set_agent_active(False)

    def _handle_emergency_stop(self, reason: str) -> None:
        self._cancel_agent()
        if self.active_model_key == "G-LIVE" and self.gemini_live.is_running:
            self.gemini_live.set_mic_enabled(False)
            self.gemini_live._player.flush()
        if self.voice.is_recording and not self.voice.is_hands_free:
            self.voice.stop_utterance()
        msg_map = {
            "DOUBLE_ESCAPE": "Durduruldu (2× Esc)",
            "MOUSE_TAKEOVER": "Kontrol sende (Fare)",
            "FAILSAFE_CORNER": "Failsafe köşesi (0,0)",
            "VOICE_STOP": "Sesli durduruldu",
            "BUTTON_STOP": "Durduruldu",
        }
        self.bridge.state_changed.emit("stopped", msg_map.get(reason, f"Durdu: {reason}"))
        QtCore.QTimer.singleShot(1400, lambda: self.bridge.state_changed.emit("idle", f"{self.active_model_key} hazır"))

    # ---- Live Dual-System Agent Execution ----

    def _dispatch_goal(self, goal: str) -> None:
        if not self._server_ready:
            self.bridge.state_changed.emit("stopped", "Model henüz hazır değil")
            return
        self._cancel_agent()
        state.clear_stopped()
        self._agent_cancel.clear()

        preset = MODEL_PRESETS[self.active_model_key]
        width, height = preset["width"], preset["height"]
        mode = self.route_mode
        dry = self.dry_run
        model_label = self.active_model_key
        is_cloud_vision = (preset["backend"] == "opencode")
        _log_live(f"GOAL start [{model_label} {width}x{height} mode={mode} dry={dry}]: \"{goal}\"")

        def _run_agent() -> None:
            reflex = None if is_cloud_vision else vlm_client.VLMClient(base_url=f"http://127.0.0.1:{self.port}/v1", model=model_label)
            cfg = router.RouterConfig(
                mode=mode,
                visual_width=width,
                visual_height=height,
                jpeg_quality=76 if is_cloud_vision else 82,
                max_reflex_tokens=48,
                enable_thinking=False,
                max_steps=8,
                dry_run=dry,
                record_dir=self.record_dir,
            )
            rt = router.DualSystemRouter(
                reflex_client=reflex or vlm_client.VLMClient(base_url=f"http://127.0.0.1:{self.port}/v1"),
                planner_client=None,
                config=cfg,
                cdp_port=self.cdp_port,
            )
            self.safety.set_agent_active(not dry)

            def _is_inside_pill(sx: int, sy: int) -> bool:
                pg = self.frameGeometry()
                return (pg.left() - 6) <= sx <= (pg.right() + 6) and (pg.top() - 6) <= sy <= (pg.bottom() + 6)

            try:
                # ---- PATH A: Direct-Vision Frontier Agent (gpt-6-luna / claude-haiku-5-5: ~1.0s, 1.0px accuracy!) ----
                if is_cloud_vision and self.planner.is_configured:
                    history: list[str] = []
                    last_sig = ""
                    repeat_hits = 0

                    for turn in range(cfg.max_steps):
                        if self._agent_cancel.is_set() or state.is_stopped():
                            break
                        self.bridge.state_changed.emit("thinking", f"“{goal}”")
                        # Hide click-ring overlay before DXGI grab so screenshot is 100% clean
                        self.bridge.clear_overlay_fx.emit()
                        time.sleep(0.025)

                        t0 = time.perf_counter()
                        pkt = rt.stream.grab(timeout_ms=25)
                        pil_img, screen_rect = pkt.crop_image(None)
                        img_b64, em = dxgi_capture.encode_image_b64(
                            pil_img, target_width=cfg.visual_width, target_height=cfg.visual_height, jpeg_quality=cfg.jpeg_quality
                        )

                        fg_hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
                        fg_win = win32_core.get_window_info(fg_hwnd) if fg_hwnd else None
                        fg_title = (fg_win or {}).get("title", "") or (fg_win or {}).get("process", "")
                        vis_wins = [
                            f"{w['title'][:40]} ({w['process']})"
                            for w in win32_core.list_windows(include_all=False)[:8]
                            if w.get("title") and "skydive turbo" not in w["title"].lower()
                        ]
                        dom_preview = ""
                        if cfg.mode == "hybrid" and fg_win and live_dom_uia.LiveUIACache.is_browser_process(fg_win.get("process", "")):
                            dom = rt.cdp.extract_dom(title_hint=fg_title)
                            if dom and dom.get("count", 0) > 0:
                                dom_preview = dom.get("compact", "")

                        steps, meta = self.planner.act_visual(
                            goal=goal,
                            image_b64=img_b64,
                            active_window=fg_title,
                            open_windows=vis_wins,
                            history=history,
                            model_override=preset["cloud_model"],
                            dom_preview=dom_preview,
                        )
                        turn_ms = round((time.perf_counter() - t0) * 1000.0, 0)
                        self.bridge.metrics_updated.emit(f"{turn_ms:.0f}ms · {model_label}")
                        _log_live(f"TURN {turn + 1} [{meta['model']} {cfg.visual_width}x{cfg.visual_height}] ({turn_ms:.0f}ms, api={meta['wall_ms']}ms, {em['bytes']//1024}KB) -> {meta['raw']}")

                        if not steps:
                            self.bridge.state_changed.emit("idle", "Aksiyon üretilmedi")
                            break

                        # Parse full action chunk
                        chunk_ops: list[action_dsl.ActionOp] = []
                        for s_obj in steps:
                            chunk_ops.extend(action_dsl.parse_actions(json.dumps(s_obj, ensure_ascii=False), coord_mode="norm1000"))

                        if not chunk_ops:
                            break

                        # Anti-loop protection
                        cur_sig = "|".join(f"{o.op}:{o.args}" for o in chunk_ops if o.op != "DONE")
                        if cur_sig and cur_sig == last_sig:
                            repeat_hits += 1
                            if repeat_hits >= 2:
                                _log_live(f"ANTI-LOOP stopping repeated chunk: {cur_sig}")
                                break
                        else:
                            last_sig = cur_sig
                            repeat_hits = 0

                        turn_done = False
                        quit_requested = False
                        for idx, op in enumerate(chunk_ops):
                            if self._agent_cancel.is_set() or state.is_stopped():
                                break
                            if op.op == "DONE":
                                turn_done = True
                                break
                            if op.op == "QUIT_SELF":
                                quit_requested = True
                                turn_done = True
                                break

                            self.bridge.state_changed.emit("acting", f"{'DRY ' if dry else ''}{op.op}")
                            if op.op in ("L", "R", "D", "MID"):
                                sx, sy = action_dsl.map_coords_to_screen(op.args["x"], op.args["y"], screen_rect, op.coord_mode)
                                if _is_inside_pill(sx, sy):
                                    _log_live(f"  [GUARD] blocked self-click on pill at ({sx}, {sy})")
                                    continue
                                _log_live(f"  -> {op.op} screen=({sx}, {sy})")
                                self.safety.notify_agent_cursor(sx, sy, grace_sec=0.45)
                                self.bridge.show_click_fx.emit(sx, sy, f"{op.op} · {turn_ms:.0f}ms", dry)
                            elif op.op in ("DRAG", "DRAW"):
                                # Give mouse-takeover guard grace while drawing continuous strokes
                                self.safety.notify_agent_cursor(screen_rect["width"] // 2, screen_rect["height"] // 2, grace_sec=8.0)
                                _log_live(f"  -> {op.op} ({len(op.args.get('strokes', []))} strokes)")

                            if op.op == "W":
                                ms = int(op.args.get("ms", 1200))
                                _log_live(f"  -> WAIT {ms}ms")
                                dl = time.perf_counter() + ms / 1000.0
                                while time.perf_counter() < dl and not self._agent_cancel.is_set() and not state.is_stopped():
                                    time.sleep(0.05)
                            else:
                                ex = rt.executor.execute_chunk(ops=[op], screen_rect=screen_rect, dry_run=dry)
                                _log_live(f"  -> EXEC {op.op}: {ex['steps'][0] if ex['steps'] else ex}")
                                if op.op in ("DRAG", "DRAW"):
                                    pos_now = win32_core.get_cursor_pos()
                                    if pos_now:
                                        self.safety.notify_agent_cursor(pos_now[0], pos_now[1], grace_sec=0.4)

                        history.append(f"Turn {turn + 1}: {meta['raw'][:180]}")
                        if quit_requested:
                            QtCore.QTimer.singleShot(50, self._quit_app)
                            return
                        if turn_done or dry:
                            _log_live(f"GOAL complete (done={turn_done}, dry={dry})")
                            break
                        # Small settle before next visual turn
                        time.sleep(0.18)

                    if not self._agent_cancel.is_set():
                        self.bridge.state_changed.emit("idle", f"Tamam · {model_label}")
                    return

                # ---- PATH B: 100% Local RX 6700 XT Mode (0.8B / 4B) ----
                assert reflex is not None
                history = []
                last_sig = ""
                repeat_hits = 0
                for step_idx in range(cfg.max_steps):
                    if self._agent_cancel.is_set() or state.is_stopped():
                        break
                    self.bridge.state_changed.emit("thinking", f"“{goal}”")
                    self.bridge.clear_overlay_fx.emit()
                    time.sleep(0.03)
                    t0 = time.perf_counter()

                    fg_hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
                    fg_win = win32_core.get_window_info(fg_hwnd) if fg_hwnd else None
                    fg_title = (fg_win or {}).get("title", "")
                    fg_proc = (fg_win or {}).get("process", "")

                    pkt = rt.stream.grab(timeout_ms=25)
                    pil_img, screen_rect = pkt.crop_image(None)
                    image_b64, _ = dxgi_capture.encode_image_b64(
                        pil_img, target_width=cfg.visual_width, target_height=cfg.visual_height, jpeg_quality=cfg.jpeg_quality
                    )
                    vis_wins = [w["title"][:35] for w in win32_core.list_windows(include_all=False)[:6] if w.get("title")]
                    hist_str = " | ".join(history[-4:])
                    user_prompt = (
                        f"Goal: {goal}\n"
                        f"Active window: {fg_title or fg_proc}\n"
                        f"Open windows: {', '.join(vis_wins) or 'none'}\n"
                        f"Previous steps: {hist_str or 'none'}\n"
                        "Look at the FULL screen screenshot and output ONLY ONE JSON action:"
                    )

                    if self._agent_cancel.is_set():
                        break

                    inf = reflex.complete(
                        system_prompt=_NATIVE_JSON_SYSTEM_PROMPT,
                        user_text=user_prompt,
                        image_b64=image_b64,
                        max_tokens=cfg.max_reflex_tokens,
                        temperature=0.0,
                        enable_thinking=False,
                    )
                    if self._agent_cancel.is_set():
                        break

                    ops = action_dsl.parse_actions(inf.text, coord_mode="norm1000")
                    step_ms = round((time.perf_counter() - t0) * 1000.0, 0)
                    self.bridge.metrics_updated.emit(f"{step_ms:.0f}ms · {model_label} · DXGI")
                    _log_live(f"STEP {step_idx + 1} [LOCAL {cfg.visual_width}] ({step_ms:.0f}ms) raw={inf.text}")

                    if not ops:
                        self.bridge.state_changed.emit("idle", f"Anlaşılamadı: {inf.text[:24]}")
                        break

                    safe_ops: list[action_dsl.ActionOp] = []
                    for op in ops:
                        if op.op in ("L", "R", "D", "MID"):
                            sx, sy = action_dsl.map_coords_to_screen(op.args["x"], op.args["y"], screen_rect, op.coord_mode)
                            if _is_inside_pill(sx, sy):
                                _log_live(f"GUARD blocked self-click on Skydive pill at ({sx}, {sy})")
                                continue
                        safe_ops.append(op)
                    ops = safe_ops
                    if not ops:
                        break

                    cur_sig = "|".join(f"{o.op}:{o.args}" for o in ops)
                    if cur_sig == last_sig and ops[0].op != "DONE":
                        repeat_hits += 1
                        if repeat_hits >= 2:
                            _log_live(f"ANTI-LOOP stopping after repeated action: {cur_sig}")
                            break
                    else:
                        last_sig = cur_sig
                        repeat_hits = 0

                    self.bridge.state_changed.emit("acting", f"{'DRY ' if dry else ''}{ops[0].op} ({step_ms:.0f}ms)")
                    for op in ops:
                        if op.op in ("L", "R", "D", "MID"):
                            sx, sy = action_dsl.map_coords_to_screen(op.args["x"], op.args["y"], screen_rect, op.coord_mode)
                            _log_live(f"  -> {op.op} screen=({sx}, {sy})")
                            self.safety.notify_agent_cursor(sx, sy, grace_sec=0.45)
                            self.bridge.show_click_fx.emit(sx, sy, f"{op.op} · {step_ms:.0f}ms", dry)

                    exec_res = rt.executor.execute_chunk(ops=ops, screen_rect=screen_rect, dry_run=dry)
                    history.append(f"Step {step_idx + 1}: {inf.text}")
                    if exec_res["done"] or dry:
                        break
                    time.sleep(0.25)

                if not self._agent_cancel.is_set():
                    self.bridge.state_changed.emit("idle", f"Tamam · {model_label}")
            except Exception as exc:
                _log_live(f"AGENT ERROR: {type(exc).__name__}: {exc}")
                self.bridge.state_changed.emit("stopped", f"Hata: {str(exc)[:42]}")
            finally:
                self.safety.set_agent_active(False)
                rt.close()
                if reflex is not None:
                    reflex.close()

        self._agent_thread = threading.Thread(target=_run_agent, daemon=True)
        self._agent_thread.start()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self._closing = True
        self._cancel_agent()
        self.gemini_live.stop()
        self.voice.close()
        self.safety.stop()
        self.planner.close()
        self.overlay.close()
        with self._server_lock:
            if self._server_mgr is not None:
                self._server_mgr.stop()
                self._server_mgr = None
        super().closeEvent(event)


def launch_skydive_ui(
    model: str = "G-LIVE",
    whisper_model: str = "base",
    port: int = 8081,
    dry_run: bool = False,
    planner_url: str | None = None,
    planner_model: str | None = None,
    planner_key: str | None = None,
    gemini_key: str | None = None,
    gemini_model: str | None = None,
    cdp_port: int = 9222,
    record_dir: str | None = None,
    use_running_server: bool = False,
) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    # Prevent accidental exit when overlay hides or tool windows transition; only × quits app
    app.setQuitOnLastWindowClosed(False)
    win = SkydivePillWindow(
        initial_model=model,
        whisper_model=whisper_model,
        port=port,
        dry_run=dry_run,
        planner_url=planner_url,
        planner_model=planner_model,
        planner_key=planner_key,
        gemini_key=gemini_key,
        gemini_model=gemini_model,
        cdp_port=cdp_port,
        record_dir=Path(record_dir) if record_dir else None,
        use_running_server=use_running_server,
    )
    win.show()
    return int(app.exec())
