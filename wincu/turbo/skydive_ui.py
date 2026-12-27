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
from . import (
    action_dsl,
    app_notes,
    dxgi_capture,
    fast_input,
    gemini_live,
    global_hook,
    instant_commands,
    live_dom_uia,
    opencode_planner,
    privacy_guard,
    providers,
    router,
    safety_gate,
    secret_store,
    settings_dialog,
    telemetry,
    vlm_client,
    voice_engine,
)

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
    "HYBRID": {
        "label": "HYBRID",
        "backend": "gemini_live",
        "warm_sniper": True,
        "width": 960,
        "height": 540,
        "desc": "Gemini Live + Lokal 0.8B GPU Sniper + Gemini Vision run_task",
    },
    "G-LIVE": {
        "label": "G-LIVE",
        "backend": "gemini_live",
        "warm_sniper": False,
        "width": 960,
        "height": 540,
        "desc": "Sadece Bulut Gemini Live (0 GB VRAM)",
    },
    "G-FAST": {
        "label": "G-FAST",
        "backend": "gemini_vision",
        "cloud_model": None,
        "width": 1280,
        "height": 720,
        "desc": "Gemini Flash Direkt Görsel Planlayıcı (Yazı / PTT / Guide)",
    },
    "DS-4.1": {
        "label": "DS-4.1",
        "backend": "byom",
        "warm_sniper": False,
        "cloud_model": "deepseek-v4.1-flash",
        "width": 1280,
        "height": 720,
        "desc": "Gemini Yok · %100 DeepSeek v4.1 Flash (1280x720, 1-px, 0 VRAM)",
    },
    "DS+0.8B": {
        "label": "DS+0.8B",
        "backend": "byom",
        "warm_sniper": True,
        "cloud_model": "deepseek-v4.1-flash",
        "width": 1280,
        "height": 720,
        "desc": "Gemini Yok · DeepSeek v4.1 Flash + Lokal RX 6700 XT 0.8B Hi-Res Sniper",
    },
    "BYOM": {
        "label": "BYOM",
        "backend": "byom",
        "cloud_model": None,
        "width": 1280,
        "height": 720,
        "desc": "Özel BYOM Sağlayıcı (OpenCode / OpenAI / Anthropic / OpenRouter / Ollama)",
    },
    "HAIKU": {
        "label": "HAIKU",
        "backend": "byom",
        "cloud_model": "claude-haiku-5-5",
        "width": 1280,
        "height": 720,
        "desc": "OpenCode Claude Haiku Vision",
    },
    "LUNA": {
        "label": "LUNA",
        "backend": "byom",
        "cloud_model": "gpt-6-luna",
        "width": 960,
        "height": 540,
        "desc": "OpenCode GPT Luna Vision",
    },
    "0.8B": {
        "label": "0.8B",
        "backend": "local",
        "model": ROOT / "models" / "Holo-3.1-0.8B" / "Holo-3.1-0.8B.Q8_0.gguf",
        "fallback_model": ROOT / "models" / "Holo-3.1-0.8B" / "Holo-3.1-0.8B.Q4_K_M.gguf",
        "mmproj": ROOT / "models" / "Holo-3.1-0.8B" / "Holo-3.1-0.8B.mmproj-Q8_0.gguf",
        "width": 1440,
        "height": 810,
        "desc": "%100 Lokal Vulkan Yüksek Çözünürlük (1440x810, 0 API)",
    },
    "4B": {
        "label": "4B",
        "backend": "local",
        "model": ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.Q4_K_M.gguf",
        "fallback_model": ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.Q4_K_M.gguf",
        "mmproj": ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.mmproj-Q8_0.gguf",
        "width": 1280,
        "height": 720,
        "desc": "%100 Lokal Vulkan Offline Mod (1280x720, 0 API)",
    },
    "DEMO": {
        "label": "DEMO",
        "backend": "demo",
        "width": 960,
        "height": 540,
        "desc": "Sıfır-Key Demo (0-API Anlık Komutlar + Guide Önizleme)",
    },
}

MODEL_CYCLE = ["DS-4.1", "DS+0.8B", "0.8B", "4B", "HYBRID", "G-LIVE", "G-FAST", "BYOM", "HAIKU", "LUNA", "DEMO"]
MODE_CYCLE = [("drive", "DRIVE"), ("guide", "GUIDE"), ("dry_run", "DRY")]
LANG_CYCLE = [("TR", "tr"), ("AUTO", None), ("EN", "en")]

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
    kind: str  # "click" | "box" | "guide_arrow" | "guide_circle" | "guide_box"
    x: int
    y: int
    w: int = 0
    h: int = 0
    label: str = ""
    color: tuple[int, int, int] = (16, 185, 129)
    created_t: float = 0.0
    duration: float = 0.65


class TargetOverlayWindow(QtWidgets.QWidget):
    """Full-screen 100% click-through translucent layer: action rings, gliding Virtual AI Cursor, and Guide Mode ink (arrows/circles/boxes)."""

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
        self.exclude_from_capture = True
        self.show_virtual_cursor = True

        # Gliding Virtual AI Cursor state
        self._cur_x = float(geo.width() // 2)
        self._cur_y = 64.0
        self._dst_x = self._cur_x
        self._dst_y = self._cur_y
        self._cur_last_t = 0.0
        self._cur_color: tuple[int, int, int] = (24, 201, 140)
        self._cur_trail: list[tuple[float, float]] = []

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        hwnd = int(self.winId())
        _apply_win32_exstyle(
            hwnd,
            add_flags=WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE,
        )
        privacy_guard.apply_exclude_from_capture(hwnd, enable=self.exclude_from_capture)

    def _glide_cursor_to(self, local_x: float, local_y: float, color: tuple[int, int, int]) -> None:
        if not self.show_virtual_cursor:
            return
        now = time.monotonic()
        if (now - self._cur_last_t) > 2.2:
            self._cur_x = local_x - 70.0
            self._cur_y = max(40.0, local_y - 55.0)
            self._cur_trail.clear()
        self._dst_x = local_x
        self._dst_y = local_y
        self._cur_color = color
        self._cur_last_t = now

    def add_click(self, abs_x: int, abs_y: int, label: str = "", dry_run: bool = False) -> None:
        color = (245, 166, 35) if dry_run else (24, 201, 140)
        lx, ly = abs_x - self._origin_x, abs_y - self._origin_y
        self._glide_cursor_to(float(lx), float(ly), color)
        self._effects.append(
            OverlayEffect(kind="click", x=lx, y=ly, label=label, color=color, created_t=time.monotonic(), duration=0.82)
        )
        if not self._timer.isActive():
            self._timer.start()
        self.show()
        self.update()

    def add_guide(self, abs_x: int, abs_y: int, shape: str = "arrow", label: str = "", w: int = 96, h: int = 42) -> None:
        """Draw Skydive Guide Mode visual ink (arrow / circle / box + callout) without touching OS input."""
        color = (56, 189, 248)  # crisp sky sapphire for non-destructive Guide mode
        lx, ly = abs_x - self._origin_x, abs_y - self._origin_y
        self._glide_cursor_to(float(lx), float(ly), color)
        sh = shape.strip().lower()
        kind = "guide_circle" if "circ" in sh else ("guide_box" if "box" in sh or "high" in sh else "guide_arrow")
        self._effects.append(
            OverlayEffect(
                kind=kind,
                x=lx,
                y=ly,
                w=max(28, int(w)),
                h=max(24, int(h)),
                label=label or "Buraya tıkla",
                color=color,
                created_t=time.monotonic(),
                duration=4.2,
            )
        )
        if not self._timer.isActive():
            self._timer.start()
        self.show()
        self.update()

    def add_box(self, abs_x: int, abs_y: int, w: int, h: int, label: str = "", dry_run: bool = False) -> None:
        color = (245, 166, 35) if dry_run else (24, 201, 140)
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
                duration=0.85,
            )
        )
        if not self._timer.isActive():
            self._timer.start()
        self.show()
        self.update()

    def clear_now(self) -> None:
        self._effects.clear()
        self._cur_trail.clear()
        self._cur_last_t = 0.0
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        now = time.monotonic()
        self._effects = [e for e in self._effects if (now - e.created_t) < e.duration]
        cursor_alive = self.show_virtual_cursor and (now - self._cur_last_t) < 1.85
        if cursor_alive:
            self._cur_x += (self._dst_x - self._cur_x) * 0.28
            self._cur_y += (self._dst_y - self._cur_y) * 0.28
            self._cur_trail.append((self._cur_x, self._cur_y))
            if len(self._cur_trail) > 9:
                self._cur_trail.pop(0)
        if not self._effects and not cursor_alive:
            self._timer.stop()
            self.hide()
        else:
            self.update()

    def _draw_callout(self, painter: QtGui.QPainter, lx: float, ly: float, text: str, alpha: int, accent: tuple[int, int, int]) -> None:
        if not text:
            return
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(text) + 18
        th = fm.height() + 10
        lx = max(10.0, min(float(self.width()) - tw - 10.0, lx))
        ly = max(10.0, min(float(self.height()) - th - 10.0, ly))
        r, g, b = accent
        painter.setPen(QtGui.QPen(QtGui.QColor(r, g, b, int(alpha * 0.72)), 1.2))
        painter.setBrush(QtGui.QColor(13, 15, 20, int(alpha * 0.92)))
        painter.drawRoundedRect(QtCore.QRectF(lx, ly, tw, th), 8.0, 8.0)
        painter.setPen(QtGui.QColor(246, 248, 250, alpha))
        painter.drawText(QtCore.QRectF(lx, ly, tw, th), QtCore.Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        now = time.monotonic()
        cursor_age = now - self._cur_last_t
        cursor_alive = self.show_virtual_cursor and self._cur_last_t > 0 and cursor_age < 1.85
        if not self._effects and not cursor_alive:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        font = QtGui.QFont("Segoe UI", 9, QtGui.QFont.Weight.DemiBold)
        painter.setFont(font)

        for ef in self._effects:
            p = max(0.0, min(1.0, (now - ef.created_t) / ef.duration))
            ease_out = 1.0 - (1.0 - p) ** 3
            fade = 1.0 - max(0.0, (p - 0.75) / 0.25) if ef.kind.startswith("guide_") else (1.0 - p * p)
            alpha = int(245 * max(0.0, min(1.0, fade)))
            r, g, b = ef.color

            if ef.kind == "click":
                cx, cy = float(ef.x), float(ef.y)
                rad = 8.0 + 28.0 * ease_out
                painter.setPen(QtGui.QPen(QtGui.QColor(r, g, b, alpha), 2.0))
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)
                painter.setBrush(QtGui.QColor(r, g, b, min(255, int(alpha * 1.1))))
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.drawEllipse(QtCore.QPointF(cx, cy), 3.5, 3.5)
                if ef.label:
                    self._draw_callout(painter, cx + 14, cy - 30 if cy > 40 else cy + 14, ef.label, alpha, ef.color)

            elif ef.kind == "guide_circle":
                cx, cy = float(ef.x), float(ef.y)
                pulse = 1.0 + 0.08 * math.sin((now - ef.created_t) * 6.5)
                rx = max(24.0, ef.w * 0.55) * pulse
                ry = max(20.0, ef.h * 0.65) * pulse
                painter.setPen(QtGui.QPen(QtGui.QColor(r, g, b, int(alpha * 0.28)), 8.0))
                painter.setBrush(QtGui.QColor(r, g, b, int(alpha * 0.08)))
                painter.drawEllipse(QtCore.QPointF(cx, cy), rx, ry)
                painter.setPen(QtGui.QPen(QtGui.QColor(r, g, b, alpha), 2.4))
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QtCore.QPointF(cx, cy), rx, ry)
                self._draw_callout(painter, cx - 50, cy - ry - 34, f"GUIDE · {ef.label}", alpha, ef.color)

            elif ef.kind == "guide_arrow":
                tx, ty = float(ef.x), float(ef.y)
                bob = math.sin((now - ef.created_t) * 7.0) * 5.0
                sx_a, sy_a = tx - 56.0 - bob, ty - 52.0 - bob
                # Target pulsing halo
                painter.setPen(QtGui.QPen(QtGui.QColor(r, g, b, alpha), 2.2))
                painter.setBrush(QtGui.QColor(r, g, b, int(alpha * 0.16)))
                painter.drawEllipse(QtCore.QPointF(tx, ty), 13.0 + abs(bob) * 0.5, 13.0 + abs(bob) * 0.5)
                # Glowing vector shaft + arrowhead
                painter.setPen(QtGui.QPen(QtGui.QColor(r, g, b, int(alpha * 0.32)), 7.0, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
                painter.drawLine(QtCore.QPointF(sx_a, sy_a), QtCore.QPointF(tx - 6, ty - 6))
                painter.setPen(QtGui.QPen(QtGui.QColor(r, g, b, alpha), 2.8, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
                painter.drawLine(QtCore.QPointF(sx_a, sy_a), QtCore.QPointF(tx - 6, ty - 6))
                head = QtGui.QPolygonF([
                    QtCore.QPointF(tx - 2, ty - 2),
                    QtCore.QPointF(tx - 16, ty - 5),
                    QtCore.QPointF(tx - 5, ty - 16),
                ])
                painter.setBrush(QtGui.QColor(r, g, b, alpha))
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.drawPolygon(head)
                self._draw_callout(painter, sx_a - 24, sy_a - 34, f"GUIDE · {ef.label}", alpha, ef.color)

            elif ef.kind in ("box", "guide_box"):
                if ef.kind == "guide_box":
                    rect = QtCore.QRectF(ef.x - ef.w / 2.0, ef.y - ef.h / 2.0, max(16, ef.w), max(16, ef.h))
                else:
                    rect = QtCore.QRectF(ef.x, ef.y, max(6, ef.w), max(6, ef.h))
                painter.setPen(QtGui.QPen(QtGui.QColor(r, g, b, alpha), 2.2))
                painter.setBrush(QtGui.QColor(r, g, b, int(alpha * 0.12)))
                painter.drawRoundedRect(rect, 8.0, 8.0)
                if ef.label:
                    prefix = "GUIDE · " if ef.kind == "guide_box" else ""
                    self._draw_callout(painter, rect.left(), rect.top() - 32, f"{prefix}{ef.label}", alpha, ef.color)

        # Draw sleek gliding Virtual AI Cursor ("↖ AI")
        if cursor_alive:
            c_fade = 1.0 - max(0.0, (cursor_age - 1.35) / 0.5)
            c_alpha = int(242 * max(0.0, min(1.0, c_fade)))
            cr, cg, cb = self._cur_color
            # Soft glowing motion trail
            for idx, (tx, ty) in enumerate(self._cur_trail[:-1]):
                ta = int(c_alpha * (idx + 1) / max(1, len(self._cur_trail)) * 0.28)
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.setBrush(QtGui.QColor(cr, cg, cb, ta))
                painter.drawEllipse(QtCore.QPointF(tx, ty), 2.5 + idx * 0.25, 2.5 + idx * 0.25)
            cx, cy = self._cur_x, self._cur_y
            ptr = QtGui.QPolygonF([
                QtCore.QPointF(cx, cy),
                QtCore.QPointF(cx, cy + 16),
                QtCore.QPointF(cx + 4.5, cy + 12.2),
                QtCore.QPointF(cx + 11.5, cy + 12.2),
            ])
            painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, c_alpha), 1.3))
            painter.setBrush(QtGui.QColor(cr, cg, cb, c_alpha))
            painter.drawPolygon(ptr)
            badge = QtCore.QRectF(cx + 12, cy + 10, 24, 15)
            painter.setPen(QtGui.QPen(QtGui.QColor(cr, cg, cb, int(c_alpha * 0.85)), 1.0))
            painter.setBrush(QtGui.QColor(13, 15, 20, int(c_alpha * 0.92)))
            painter.drawRoundedRect(badge, 6.0, 6.0)
            painter.setFont(QtGui.QFont("Segoe UI", 7, QtGui.QFont.Weight.Bold))
            painter.setPen(QtGui.QColor(246, 248, 250, c_alpha))
            painter.drawText(badge, QtCore.Qt.AlignmentFlag.AlignCenter, "AI")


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
    show_guide_fx = QtCore.Signal(int, int, str, str, int, int)
    show_reply = QtCore.Signal(str)
    confirm_risk_req = QtCore.Signal(str)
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
        initial_model: str = "DS-4.1",
        whisper_model: str = "auto",
        port: int = 8081,
        dry_run: bool = False,
        planner_provider: str | None = None,
        planner_url: str | None = None,
        planner_model: str | None = None,
        planner_key: str | None = None,
        gemini_key: str | None = None,
        gemini_model: str | None = None,
        cdp_port: int = 9222,
        record_dir: Path | None = None,
        use_running_server: bool = False,
        demo: bool = False,
        operating_mode: str | None = None,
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
        self._settings = secret_store.load_settings()
        self.operating_mode = "dry_run" if dry_run else (operating_mode or str(self._settings.get("operating_mode", "drive")))
        self.safety_level = str(self._settings.get("safety_level", "auto"))
        self.dry_run = (self.operating_mode == "dry_run")
        self._exclude_hud_from_capture = bool(self._settings.get("exclude_hud_from_capture", True))
        self._privacy_redact_passwords = bool(self._settings.get("privacy_redact_passwords", True))
        self._private_app = str(self._settings.get("private_app", "") or "")
        self._excluded_apps: list[str] = list(self._settings.get("excluded_apps") or [])

        self.instant = instant_commands.InstantCommandEngine()
        self.planner = providers.UniversalVisionPlanner(
            provider=planner_provider,
            base_url=planner_url,
            model=planner_model,
            api_key=planner_key,
        )
        self.gemini_planner = providers.UniversalVisionPlanner(
            provider="gemini",
            api_key=gemini_key,
        )
        self.gemini_live = gemini_live.GeminiLiveEngine(
            api_key=gemini_key,
            model=gemini_model,
            video_width=960,
            video_height=540,
            video_fps=2.0,
            dry_run=self.dry_run,
            speaker_muted=False,
            planner=self.planner if self.planner.is_configured else self.gemini_planner,
            cdp_port=cdp_port,
        )
        self.gemini_live.operating_mode = self.operating_mode
        self.gemini_live.safety_level = self.safety_level
        self.gemini_live.hud_excluded_from_capture = self._exclude_hud_from_capture
        self._speaker_muted = False

        # Smart startup selection: DEMO -> HYBRID (Gemini + local 0.8B) -> G-LIVE -> BYOM -> local 0.8B/4B -> DEMO
        has_local_08 = SERVER_EXE.exists() and (MODEL_PRESETS["0.8B"]["model"].exists() or MODEL_PRESETS["0.8B"]["fallback_model"].exists())
        has_local_4b = SERVER_EXE.exists() and MODEL_PRESETS["4B"]["model"].exists()
        if demo:
            initial_model = "DEMO"
        elif initial_model not in MODEL_PRESETS:
            initial_model = "HYBRID" if has_local_08 else "G-LIVE"
        if initial_model == "HYBRID" and not has_local_08 and self.gemini_live.is_configured:
            initial_model = "G-LIVE"
        if MODEL_PRESETS[initial_model]["backend"] in ("gemini_live", "gemini_vision") and not self.gemini_live.is_configured:
            if self.planner.is_configured:
                initial_model = "BYOM"
            elif has_local_08:
                initial_model = "0.8B"
            elif has_local_4b:
                initial_model = "4B"
            else:
                initial_model = "DEMO"
        elif MODEL_PRESETS[initial_model]["backend"] == "byom" and not self.planner.is_configured:
            initial_model = ("HYBRID" if has_local_08 else "G-LIVE") if self.gemini_live.is_configured else ("0.8B" if has_local_08 else "DEMO")
        elif MODEL_PRESETS[initial_model]["backend"] == "local":
            mp = MODEL_PRESETS[initial_model]
            if not (SERVER_EXE.exists() and (mp["model"].exists() or mp["fallback_model"].exists())):
                initial_model = "G-LIVE" if self.gemini_live.is_configured else "DEMO"

        self.active_model_key = initial_model
        self._lang_idx = 0  # TR | AUTO | EN
        self.route_mode = "visual"
        self.cdp_port = cdp_port
        self.record_dir = record_dir
        self.use_running_server = use_running_server

        self._expanded = False
        self._text_open = False
        self._reply_open = False
        self._confirm_open = False
        self._reply_timer = QtCore.QTimer(self)
        self._reply_timer.setSingleShot(True)
        self._reply_timer.setInterval(11000)
        self._reply_timer.timeout.connect(self._hide_reply)
        self._confirm_ev = threading.Event()
        self._confirm_result = False
        self._confirm_countdown = 15
        self._confirm_timer = QtCore.QTimer(self)
        self._confirm_timer.setInterval(1000)
        self._confirm_timer.timeout.connect(self._tick_confirm_countdown)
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
        self.overlay.exclude_from_capture = self._exclude_hud_from_capture
        self.overlay.show_virtual_cursor = bool(self._settings.get("show_virtual_cursor", True))
        self.bridge = _UIBridge()
        self.voice = voice_engine.LocalVoiceEngine(whisper_model=whisper_model, language="tr")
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
        self.gemini_live.on_guide_fx = self.bridge.show_guide_fx.emit
        self.gemini_live.on_clear_overlay = self.bridge.clear_overlay_fx.emit
        self.gemini_live.on_notify_cursor = self.safety.notify_agent_cursor
        self.gemini_live.on_set_agent_active = self.safety.set_agent_active
        self.gemini_live.on_is_inside_pill = self._is_point_in_pill_cache
        self.gemini_live.on_confirm_risk = self._confirm_risk_blocking
        self.gemini_live.on_quit_self = self.bridge.quit_self_req.emit
        self.gemini_live.on_log = _log_live

        if self.gemini_live.is_configured:
            _log_live("GEMINI LIVE READY (DPAPI/env key loaded)")
        else:
            _log_live("GEMINI LIVE beklemede -> Dock ⚙ Ayarlar'dan API key ekleyebilirsin (veya DEMO kullan).")
        if self.planner.is_configured:
            _log_live(f"BYOM PLANNER READY: {self.planner.provider}:{self.planner.model} @ {self.planner.base_url}")

        self._build_ui()
        self._wire_signals()
        self._position_top_center()

        self.safety.start()
        if not self._is_live_preset() and self.active_model_key != "DEMO":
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
            QPushButton[kind="guide_ok"] {
                background: rgba(56, 189, 248, 30);
                border: 1px solid rgba(56, 189, 248, 120);
                color: #BAE6FD;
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
        self.btn_model.setToolTip("Hazır modlar: HYBRID (Gemini Live + 0.8B Sniper) → G-LIVE (0 VRAM) → G-FAST (Gemini Flash) → 0.8B / 4B (Lokal) → DEMO")
        self.btn_model.clicked.connect(self._toggle_model)
        cl.addWidget(self.btn_model)

        self.btn_spk = QtWidgets.QPushButton("SPK")
        self.btn_spk.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_spk.setToolTip("Gemini Live sesli yanıtı aç/kapat (SPK / MUTE)")
        self.btn_spk.clicked.connect(self._toggle_speaker)
        cl.addWidget(self.btn_spk)

        self.btn_lang = QtWidgets.QPushButton("TR")
        self.btn_lang.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_lang.setProperty("active", True)
        self.btn_lang.setToolTip("Lokal Whisper ses dili (DS-4.1 / DS+0.8B / Lokal): TR → AUTO → EN")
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

        self.btn_dry = QtWidgets.QPushButton("DRIVE")
        self.btn_dry.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_dry.setToolTip("Çalışma modu: DRIVE (gerçek kontrol) → GUIDE (sadece ok/çember göster) → DRY (önizleme)")
        self.btn_dry.clicked.connect(self._toggle_dry)
        cl.addWidget(self.btn_dry)

        self.btn_settings = QtWidgets.QPushButton("⚙")
        self.btn_settings.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_settings.setProperty("kind", "icon")
        self.btn_settings.setToolTip("Ayarlar · BYOM Modeller · DPAPI Key Kasası · Gizlilik & Notlar")
        self.btn_settings.clicked.connect(self._open_settings)
        cl.addWidget(self.btn_settings)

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
        self.btn_close.setToolTip("wincu-live'ı kapat")
        self.btn_close.clicked.connect(self._quit_app)
        cl.addWidget(self.btn_close)

        row1.addWidget(self.controls_box)
        outer.addLayout(row1)

        # Row 2: Inline Risk Confirmation Bar (shown when SafetyGate asks permission for critical actions)
        self.confirm_bar = QtWidgets.QWidget(self)
        cbl = QtWidgets.QHBoxLayout(self.confirm_bar)
        cbl.setContentsMargins(4, 2, 4, 0)
        cbl.setSpacing(6)
        self.lbl_confirm = QtWidgets.QLabel("⚠ Onay gerekiyor")
        self.lbl_confirm.setStyleSheet("color: #FDE68A; font-size: 11px; font-weight: 600;")
        cbl.addWidget(self.lbl_confirm, 1)
        self.btn_allow = QtWidgets.QPushButton("✓ İzin Ver")
        self.btn_allow.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_allow.setProperty("kind", "live_ok")
        self.btn_allow.clicked.connect(lambda: self._resolve_confirm(True))
        cbl.addWidget(self.btn_allow)
        self.btn_deny = QtWidgets.QPushButton("✕ İptal")
        self.btn_deny.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_deny.setProperty("danger", True)
        self.btn_deny.clicked.connect(lambda: self._resolve_confirm(False))
        cbl.addWidget(self.btn_deny)
        self.confirm_bar.hide()
        outer.addWidget(self.confirm_bar)

        # Row 3: Sleek inline command bar (Ctrl+Shift+Space or ✎)
        self.txt_input = QtWidgets.QLineEdit(self)
        self.txt_input.setMinimumWidth(340)
        self.txt_input.setPlaceholderText("Komut veya soru yaz (0-API hızlı / 2–10 adım / sohbet)… · Enter / Esc")
        self.txt_input.returnPressed.connect(self._submit_text_command)
        self.txt_input.hide()
        outer.addWidget(self.txt_input)

        # Row 4: Skydive-style On-Screen Text Reply Bubble (silent AI replies & explanations!)
        self.reply_bar = QtWidgets.QWidget(self)
        self.reply_bar.setStyleSheet(
            "background: rgba(255, 255, 255, 9); border: 1px solid rgba(56, 189, 248, 55); border-radius: 11px;"
        )
        rbl = QtWidgets.QHBoxLayout(self.reply_bar)
        rbl.setContentsMargins(10, 6, 8, 6)
        rbl.setSpacing(8)
        self.lbl_reply = QtWidgets.QLabel("")
        self.lbl_reply.setWordWrap(True)
        self.lbl_reply.setMaximumWidth(400)
        self.lbl_reply.setStyleSheet(
            "background: transparent; border: none; color: #F1F5F9; font-size: 12px; font-weight: 500;"
        )
        rbl.addWidget(self.lbl_reply, 1)
        self.btn_reply_close = QtWidgets.QPushButton("×")
        self.btn_reply_close.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_reply_close.setProperty("kind", "icon")
        self.btn_reply_close.setToolTip("Yanıtı kapat")
        self.btn_reply_close.clicked.connect(self._hide_reply)
        rbl.addWidget(self.btn_reply_close, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        self.reply_bar.hide()
        outer.addWidget(self.reply_bar)

        self._apply_operating_mode_badge()
        self._sync_mode_buttons()
        self._refresh_layout_mode()

    def _apply_operating_mode_badge(self) -> None:
        m = self.operating_mode
        if m == "guide":
            self.btn_dry.setText("GUIDE")
            self.btn_dry.setProperty("active", False)
            self.btn_dry.setProperty("kind", "guide_ok")
        elif m == "dry_run":
            self.btn_dry.setText("DRY")
            self.btn_dry.setProperty("active", True)
            self.btn_dry.setProperty("kind", "")
        else:
            self.btn_dry.setText("DRIVE")
            self.btn_dry.setProperty("active", False)
            self.btn_dry.setProperty("kind", "live_ok")
        self.btn_dry.style().polish(self.btn_dry)

    def _is_live_preset(self) -> bool:
        return MODEL_PRESETS.get(self.active_model_key, {}).get("backend") == "gemini_live"

    def _sync_mode_buttons(self) -> None:
        """Keep dock razor-clean: hide Whisper/CDP/PTT dev toggles when running native HYBRID/G-LIVE or DEMO."""
        is_live = self._is_live_preset()
        is_demo = (self.active_model_key == "DEMO")
        self.btn_spk.setVisible(is_live)
        self.btn_lang.setVisible(not is_live and not is_demo)
        self.btn_route.setVisible(not is_live and not is_demo)
        self.btn_vad.setVisible(not is_live and not is_demo)

    def _wire_signals(self) -> None:
        self.bridge.state_changed.connect(self._apply_ui_state)
        self.bridge.audio_level.connect(self.dots.set_audio_level)
        self.bridge.metrics_updated.connect(self._apply_metrics)
        self.bridge.show_click_fx.connect(self.overlay.add_click)
        self.bridge.show_box_fx.connect(self.overlay.add_box)
        self.bridge.show_guide_fx.connect(self.overlay.add_guide)
        self.bridge.show_reply.connect(self._show_reply)
        self.bridge.confirm_risk_req.connect(self._show_confirm_bar)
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
        hwnd = int(self.winId())
        _apply_win32_exstyle(
            hwnd,
            add_flags=WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE,
        )
        privacy_guard.apply_exclude_from_capture(hwnd, enable=self._exclude_hud_from_capture)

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
        show_controls = self._expanded or self._text_open or self._confirm_open
        show_status = show_controls or self._reply_open or self._ui_state in ("booting", "listening", "transcribing", "thinking", "acting", "stopped")
        self.controls_box.setVisible(show_controls)
        self.lbl_status.setVisible(show_status)
        self.confirm_bar.setVisible(self._confirm_open)
        self.txt_input.setVisible(self._text_open)
        self.reply_bar.setVisible(self._reply_open)
        self._recenter_keeping_anchor()

    def _show_reply(self, text: str) -> None:
        txt = (text or "").strip()
        if not txt:
            return
        self.lbl_reply.setText(txt[:360] + ("…" if len(txt) > 360 else ""))
        self._reply_open = True
        self._reply_timer.start()
        self._refresh_layout_mode()

    def _hide_reply(self) -> None:
        self._reply_timer.stop()
        if self._reply_open:
            self._reply_open = False
            self._refresh_layout_mode()

    def _do_collapse(self) -> None:
        if not self._text_open and not self._confirm_open and not self.underMouse():
            self._expanded = False
            self._refresh_layout_mode()

    def enterEvent(self, event: QtCore.QEvent) -> None:
        self._collapse_timer.stop()
        if self._reply_open:
            self._reply_timer.stop()
        if not self._expanded:
            self._expanded = True
            self._refresh_layout_mode()
        super().enterEvent(event)

    def leaveEvent(self, event: QtCore.QEvent) -> None:
        if self._reply_open:
            self._reply_timer.start()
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
        is_tall = self._text_open or self._confirm_open or self._reply_open
        radius = min(pill.height() / 2.0, 21.0) if not is_tall else 18.0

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
            want_sniper = bool(preset.get("warm_sniper", False)) and bool(self._settings.get("auto_warm_sniper", True))

            def _start_live() -> None:
                self.gemini_live.dry_run = self.dry_run
                if not want_sniper:
                    self.gemini_live.set_sniper_url(None)
                    with self._server_lock:
                        if self._server_mgr is not None:
                            self._server_mgr.stop()
                            self._server_mgr = None
                            self._running_local_key = None
                ok = self.gemini_live.start()
                self._server_ready = ok

            def _warm_local_sniper() -> None:
                """Warm RX 6700 XT Holo-3.1-0.8B Vulkan sniper (~1 GB VRAM, ~450 ms) in background without blocking HYBRID."""
                with self._server_lock:
                    if self.active_model_key != key:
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
                        _log_live("SNIPER INFO: local 0.8B not found -> smart_click will use UIA + cloud fallback")
                        return
                    try:
                        _log_live(f"SNIPER warming local 0.8B ({m_path.name}, ctx=4096, img_tokens=1024..2048) on :{self.port} ...")
                        mgr = vlm_client.LlamaServerManager(
                            server_exe=SERVER_EXE,
                            model_path=m_path,
                            mmproj_path=mm_path,
                            port=self.port,
                            ctx_size=4096,
                            gpu_layers=99,
                            flash_attn="on",
                            image_min_tokens=1024,
                            image_max_tokens=2048,
                        )
                        mgr.start(wait_timeout=90.0, log_path=ROOT / ".cu_state" / "skydive_sniper_0.8B.log")
                        if self._closing or self.active_model_key != key:
                            mgr.stop()
                            return
                        self._server_mgr = mgr
                        self._running_local_key = "0.8B"
                        self.gemini_live.set_sniper_url(f"http://127.0.0.1:{self.port}/v1")
                        _log_live(f"SNIPER READY: local Holo-3.1-0.8B Vulkan HI-RES (1280x720/1600x900) on http://127.0.0.1:{self.port}/v1")
                    except Exception as exc:
                        _log_live(f"SNIPER WARN (local 0.8B unavailable, using UIA+cloud fallback): {exc}")

            threading.Thread(target=_start_live, daemon=True).start()
            if want_sniper:
                threading.Thread(target=_warm_local_sniper, daemon=True).start()
            return

        # Zero-Key DEMO mode (0-API instant commands + Guide overlay showcase + Settings ⚙)
        if preset["backend"] == "demo":
            with self._server_lock:
                if self._server_mgr is not None:
                    self._server_mgr.stop()
                    self._server_mgr = None
                    self._running_local_key = None
            self._server_ready = True
            _log_live("MODE READY: DEMO (Zero-Key · 0-API instant commands + Guide preview · click ⚙ to add keys)")
            self.bridge.state_changed.emit("idle", "DEMO · ✎ yaz veya ⚙ key ekle")
            return

        # Preload Whisper lazily if user switched away from HYBRID / G-LIVE / DEMO
        self.voice.preload_async()

        # Universal BYOM or Gemini Flash Direct-Vision models (including Zero-Gemini DS-4.1 & DS+0.8B!)
        if preset["backend"] in ("byom", "gemini_vision"):
            want_sniper = bool(preset.get("warm_sniper", False))

            def _cloud_ready() -> None:
                if not want_sniper:
                    with self._server_lock:
                        if self._server_mgr is not None:
                            self._server_mgr.stop()
                            self._server_mgr = None
                            self._running_local_key = None
                pl = self.gemini_planner if preset["backend"] == "gemini_vision" else self.planner
                pl.reload_config()
                if pl.is_configured:
                    self._server_ready = True
                    mdl_name = preset.get("cloud_model") or pl.model
                    _log_live(f"MODE READY: {key} ({pl.provider}:{mdl_name} Direct Vision {preset['width']}x{preset['height']}, sniper={want_sniper})")
                    self.bridge.state_changed.emit("idle", f"{key} hazır · ✎ yaz / Ctrl+Space")
                else:
                    self._server_ready = False
                    self.bridge.state_changed.emit("stopped", "Key eksik · ⚙ Ayarlar'dan ekle")

            def _warm_byom_sniper() -> None:
                with self._server_lock:
                    if self.active_model_key != key:
                        return
                    if self._server_mgr is not None and self._running_local_key == "0.8B":
                        _log_live(f"SNIPER REUSED ({key}): local Holo-3.1-0.8B Vulkan on :{self.port}")
                        return
                    if self._server_mgr is not None:
                        self._server_mgr.stop()
                        self._server_mgr = None
                        self._running_local_key = None
                    sp = MODEL_PRESETS["0.8B"]
                    m_path = sp["model"] if sp["model"].exists() else sp["fallback_model"]
                    mm_path = sp["mmproj"]
                    if not SERVER_EXE.exists() or not m_path.exists():
                        _log_live(f"SNIPER INFO ({key}): local 0.8B not found -> using {key} cloud vision")
                        return
                    try:
                        _log_live(f"SNIPER warming local 0.8B ({m_path.name}, ctx=4096, img_tokens=1024..2048) for {key} on :{self.port} ...")
                        mgr = vlm_client.LlamaServerManager(
                            server_exe=SERVER_EXE,
                            model_path=m_path,
                            mmproj_path=mm_path,
                            port=self.port,
                            ctx_size=4096,
                            gpu_layers=99,
                            flash_attn="on",
                            image_min_tokens=1024,
                            image_max_tokens=2048,
                        )
                        mgr.start(wait_timeout=90.0, log_path=ROOT / ".cu_state" / "skydive_sniper_0.8B.log")
                        if self._closing or self.active_model_key != key:
                            mgr.stop()
                            return
                        self._server_mgr = mgr
                        self._running_local_key = "0.8B"
                        _log_live(f"SNIPER READY ({key}): local Holo-3.1-0.8B HI-RES on http://127.0.0.1:{self.port}/v1")
                    except Exception as exc:
                        _log_live(f"SNIPER WARN ({key}): {exc}")

            threading.Thread(target=_cloud_ready, daemon=True).start()
            if want_sniper:
                threading.Thread(target=_warm_byom_sniper, daemon=True).start()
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
                    _log_live(f"SERVER starting {key} ({m_path.name}, {preset['width']}x{preset['height']}, img_tokens=1024..2048) on :{self.port} ...")
                    mgr = vlm_client.LlamaServerManager(
                        server_exe=SERVER_EXE,
                        model_path=m_path,
                        mmproj_path=mm_path,
                        port=self.port,
                        ctx_size=4096,
                        gpu_layers=99,
                        flash_attn="on",
                        image_min_tokens=1024,
                        image_max_tokens=2048,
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
        has_local_08 = SERVER_EXE.exists() and (MODEL_PRESETS["0.8B"]["model"].exists() or MODEL_PRESETS["0.8B"]["fallback_model"].exists())
        avail = []
        for k in MODEL_CYCLE:
            b = MODEL_PRESETS[k]["backend"]
            if b == "demo":
                avail.append(k)
            elif b == "local":
                if SERVER_EXE.exists() and (MODEL_PRESETS[k]["model"].exists() or MODEL_PRESETS[k]["fallback_model"].exists()):
                    avail.append(k)
            elif b == "gemini_vision" and self.gemini_planner.is_configured:
                avail.append(k)
            elif b == "byom" and self.planner.is_configured:
                if k in ("DS-4.1", "DS+0.8B", "HAIKU", "LUNA") and self.planner.provider != "opencode":
                    continue
                if k == "DS+0.8B" and not has_local_08:
                    continue
                if k == "BYOM" and self.planner.provider in ("gemini", "opencode"):
                    continue  # G-FAST / DS-4.1 already represent clean presets
                avail.append(k)
            elif b == "gemini_live" and self.gemini_live.is_configured:
                if k == "HYBRID" and not has_local_08:
                    continue  # Show HYBRID when local 0.8B sniper is installed
                avail.append(k)
        if not avail:
            avail = ["DEMO"]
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
        codes = [c for c, _ in MODE_CYCLE]
        cur = codes.index(self.operating_mode) if self.operating_mode in codes else 0
        self.operating_mode = codes[(cur + 1) % len(codes)]
        self.dry_run = (self.operating_mode == "dry_run")
        self.gemini_live.dry_run = self.dry_run
        self.gemini_live.operating_mode = self.operating_mode
        secret_store.save_settings({"operating_mode": self.operating_mode})
        self._apply_operating_mode_badge()
        _log_live(f"OPERATING MODE -> {self.operating_mode.upper()}")

    def _open_settings(self) -> None:
        _apply_win32_exstyle(int(self.winId()), remove_flags=WS_EX_NOACTIVATE)
        dlg = settings_dialog.SettingsDialog(self, on_saved=self._on_settings_saved)
        dlg.exec()
        _apply_win32_exstyle(int(self.winId()), add_flags=WS_EX_NOACTIVATE)

    def _on_settings_saved(self, updated: dict[str, Any]) -> None:
        self._settings = updated
        self.operating_mode = str(updated.get("operating_mode", "drive"))
        self.safety_level = str(updated.get("safety_level", "auto"))
        self.dry_run = (self.operating_mode == "dry_run")
        self._exclude_hud_from_capture = bool(updated.get("exclude_hud_from_capture", True))
        self._privacy_redact_passwords = bool(updated.get("privacy_redact_passwords", True))
        self._private_app = str(updated.get("private_app", "") or "")
        self._excluded_apps = list(updated.get("excluded_apps") or [])

        self.overlay.exclude_from_capture = self._exclude_hud_from_capture
        self.overlay.show_virtual_cursor = bool(updated.get("show_virtual_cursor", True))
        privacy_guard.apply_exclude_from_capture(int(self.winId()), enable=self._exclude_hud_from_capture)
        privacy_guard.apply_exclude_from_capture(int(self.overlay.winId()), enable=self._exclude_hud_from_capture)

        self.planner.reload_config()
        self.gemini_planner.reload_config()
        self.voice.reload_backend()
        self.gemini_live.reload_api_key()
        self.gemini_live.reload_settings()
        self.gemini_live.planner = self.planner if self.planner.is_configured else self.gemini_planner
        self.gemini_live.dry_run = self.dry_run
        self.gemini_live.operating_mode = self.operating_mode
        self.gemini_live.safety_level = self.safety_level
        self._apply_operating_mode_badge()
        _log_live(f"SETTINGS APPLIED: mode={self.operating_mode} safety={self.safety_level} planner={self.planner.provider}:{self.planner.model} hud_hidden={self._exclude_hud_from_capture}")

        # Auto-upgrade out of DEMO if user just added a Gemini or BYOM key!
        has_local_08 = SERVER_EXE.exists() and (MODEL_PRESETS["0.8B"]["model"].exists() or MODEL_PRESETS["0.8B"]["fallback_model"].exists())
        if self.active_model_key == "DEMO":
            if self.gemini_live.is_configured:
                self.active_model_key = "HYBRID" if has_local_08 else "G-LIVE"
            elif self.planner.is_configured:
                self.active_model_key = "BYOM"
            self.btn_model.setText(self.active_model_key)
            self._launch_model_async(self.active_model_key)
        elif self._is_live_preset() and self.gemini_live.is_configured and not self.gemini_live.is_running:
            self._launch_model_async(self.active_model_key)

    # ---- Inline Risk Confirmation Pill (Thread-Safe Fail-Closed) ----

    def _confirm_risk_blocking(self, decision: safety_gate.RiskDecision) -> bool:
        self._confirm_ev.clear()
        self._confirm_result = False
        self.bridge.confirm_risk_req.emit(decision.summary)
        self._confirm_ev.wait(timeout=16.0)
        return self._confirm_result

    def _show_confirm_bar(self, summary: str) -> None:
        self._confirm_countdown = 15
        self._confirm_open = True
        self._expanded = True
        self._confirm_summary = summary[:44]
        self.lbl_confirm.setText(f"⚠ {self._confirm_summary} ({self._confirm_countdown}s)")
        self._confirm_timer.start()
        self._refresh_layout_mode()

    def _tick_confirm_countdown(self) -> None:
        self._confirm_countdown -= 1
        if self._confirm_countdown <= 0:
            self._resolve_confirm(False)
        else:
            self.lbl_confirm.setText(f"⚠ {getattr(self, '_confirm_summary', 'Onay')} ({self._confirm_countdown}s)")

    def _resolve_confirm(self, approved: bool) -> None:
        self._confirm_timer.stop()
        self._confirm_result = bool(approved)
        self._confirm_open = False
        self._refresh_layout_mode()
        self._confirm_ev.set()

    def _try_instant_or_demo(self, raw_cmd: str) -> bool:
        """Run Zero-API instant commands (~2-15 ms) or Demo Guide showcase before hitting any LLM."""
        txt = raw_cmd.strip()
        if not txt:
            return True
        low = txt.lower().strip(".!?, ")

        # Scripted zero-key Guide showcase (try with `skydive.cmd --demo`!)
        if low in ("demo", "demo guide", "test guide", "göster demo"):
            screen = QtGui.QGuiApplication.primaryScreen()
            geo = screen.geometry() if screen else QtCore.QRect(0, 0, 1920, 1080)
            cx, cy = geo.x() + geo.width() // 2, geo.y() + geo.height() // 2
            self.overlay.add_guide(cx - 120, cy - 30, "arrow", "Zero-Key Guide Oku (tıklamaz!)", 120, 46)
            QtCore.QTimer.singleShot(
                750,
                lambda: self.overlay.add_guide(cx + 140, cy + 40, "circle", "Burayı vurguladım!", 130, 56),
            )
            self.bridge.state_changed.emit("acting", "DEMO Guide çalışıyor (0 API)")
            self.bridge.metrics_updated.emit("0ms · DEMO")
            telemetry.record_event(route="demo_guide", action=low, ok=True, mode="guide", total_ms=0.5)
            return True

        hit = self.instant.match(txt)
        if hit is None:
            return False

        t0 = time.perf_counter()
        gate = safety_gate.SafetyGate(
            operating_mode=self.operating_mode,
            safety_level=self.safety_level,
            confirm_callback=self._confirm_risk_blocking,
        )
        fg_hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
        fg_win = win32_core.get_window_info(fg_hwnd) if fg_hwnd else None
        fg_title = (fg_win or {}).get("title", "")

        def _exec_instant() -> None:
            exe = action_dsl.ActionChunkExecutor()
            try:
                screen = QtGui.QGuiApplication.primaryScreen()
                geo = screen.geometry() if screen else QtCore.QRect(0, 0, 1920, 1080)
                srect = {"x": geo.x(), "y": geo.y(), "width": geo.width(), "height": geo.height()}
                for op in hit.ops:
                    dec = gate.evaluate(op, active_window=fg_title)
                    if not dec.allowed:
                        self.bridge.state_changed.emit("idle", f"Engellendi ({dec.decision})")
                        telemetry.record_event(route="instant_0api", action=hit.intent, ok=False, mode=self.operating_mode, total_ms=round((time.perf_counter() - t0) * 1000.0, 1), note=dec.reason)
                        return
                    dry_op = self.dry_run or dec.decision == "dry_run"
                    t_d = time.perf_counter()
                    exe.execute_chunk([op], screen_rect=srect, dry_run=dry_op)
                    d_ms = round((time.perf_counter() - t_d) * 1000.0, 1)
                    tot_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    _log_live(f"INSTANT 0-API [{hit.intent}] ({tot_ms}ms, dry={dry_op}): {hit.reply}")
                    telemetry.record_event(route="instant_0api", action=hit.intent, ok=True, mode=self.operating_mode, dispatch_ms=d_ms, total_ms=tot_ms)
                    self.bridge.metrics_updated.emit(f"{tot_ms:.0f}ms · 0-API")
                    self.bridge.state_changed.emit("acting", hit.reply)
                    self.bridge.show_reply.emit(f"{hit.reply} ({tot_ms:.0f} ms · 0-API)")
                    QtCore.QTimer.singleShot(900, lambda: self.bridge.state_changed.emit("idle", f"{self.active_model_key} hazır"))
            except Exception as exc:
                _log_live(f"INSTANT ERROR: {exc}")
                self.bridge.state_changed.emit("stopped", f"Hata: {str(exc)[:34]}")
            finally:
                exe.close()

        threading.Thread(target=_exec_instant, daemon=True).start()
        return True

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
        self._hide_reply()
        if not cmd:
            return
        # Expand saved routine macro if user invoked one by name
        rt_hit = app_notes.match_routine(cmd)
        if rt_hit:
            cmd = str(rt_hit["goal"])
            _log_live(f"ROUTINE '{rt_hit['name']}' -> \"{cmd}\"")
        # 1. Try 0-API Instant Command fast-path (<15 ms, $0 cost!) first!
        if self._try_instant_or_demo(cmd):
            return
        # 2. Otherwise dispatch to Live WebSocket or active BYOM/local agent
        if self._is_live_preset() and self.gemini_live.is_running:
            QtCore.QTimer.singleShot(45, lambda c=cmd: self.gemini_live.send_text(c))
        else:
            QtCore.QTimer.singleShot(45, lambda c=cmd: self._dispatch_goal(c))

    def _on_dots_clicked(self) -> None:
        if self.active_model_key == "DEMO":
            self._try_instant_or_demo("demo guide")
            return
        if self._is_live_preset():
            if not self.gemini_live.is_running:
                self._launch_model_async(self.active_model_key)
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

        _log_live(f"VOICE [{res.backend}] ({res.language}, {res.audio_sec}s, STT {res.stt_ms:.0f}ms): \"{txt}\"")

        # Instant spoken stop keywords
        low = txt.lower().strip(".!?, ")
        if low in ("dur", "iptal", "stop", "cancel", "bırak"):
            self._handle_emergency_stop("VOICE_STOP")
            return

        stt_tag = "VK-STT" if res.backend == "vulkan_whisper" else ("G-STT" if res.backend == "gemini_stt" else "STT")
        self.bridge.metrics_updated.emit(f"{stt_tag} {res.stt_ms:.0f}ms")
        rt_hit = app_notes.match_routine(txt)
        if rt_hit:
            txt = str(rt_hit["goal"])
        if self._try_instant_or_demo(txt):
            return
        self._dispatch_goal(txt)

    def _cancel_agent(self) -> None:
        self._agent_cancel.set()
        self.gemini_live.cancel_active_task()
        self.safety.set_agent_active(False)

    def _handle_emergency_stop(self, reason: str) -> None:
        self._cancel_agent()
        if self._is_live_preset() and self.gemini_live.is_running:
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
        preset = MODEL_PRESETS[self.active_model_key]
        if preset["backend"] == "demo":
            self.bridge.state_changed.emit("idle", "DEMO: 0-API komut veya ⚙ key ekle")
            return
        self._cancel_agent()
        state.clear_stopped()
        run_cancel = threading.Event()
        self._agent_cancel = run_cancel

        width, height = preset["width"], preset["height"]
        mode = self.route_mode
        op_mode = self.operating_mode
        dry = self.dry_run or (op_mode == "dry_run")
        model_label = self.active_model_key
        is_cloud_vision = preset["backend"] in ("byom", "gemini_vision")
        active_planner = self.gemini_planner if preset["backend"] == "gemini_vision" else self.planner
        _log_live(f"GOAL start [{model_label} {width}x{height} mode={op_mode} dry={dry}]: \"{goal}\"")

        def _run_agent() -> None:
            reflex = None if is_cloud_vision else vlm_client.VLMClient(base_url=f"http://127.0.0.1:{self.port}/v1", model=model_label)
            cfg = router.RouterConfig(
                mode=mode,
                visual_width=width,
                visual_height=height,
                jpeg_quality=84 if is_cloud_vision else 88,
                max_reflex_tokens=48,
                enable_thinking=False,
                max_steps=10,
                dry_run=dry,
                record_dir=self.record_dir,
            )
            rt = router.DualSystemRouter(
                reflex_client=reflex or vlm_client.VLMClient(base_url=f"http://127.0.0.1:{self.port}/v1"),
                planner_client=None,
                config=cfg,
                cdp_port=self.cdp_port,
            )
            gate = safety_gate.SafetyGate(
                operating_mode=op_mode,
                safety_level=self.safety_level,
                confirm_callback=self._confirm_risk_blocking,
            )
            self.safety.set_agent_active(op_mode == "drive")

            def _is_inside_pill(sx: int, sy: int) -> bool:
                return self._is_point_in_pill_cache(sx, sy)

            try:
                # ---- PATH A: Universal BYOM / Gemini Flash Direct-Vision Agent ----
                if is_cloud_vision and active_planner.is_configured:
                    # In GUIDE mode, locate and draw glowing Guide ink without clicking!
                    if op_mode == "guide":
                        self.bridge.state_changed.emit("thinking", f"Guide · “{goal[:26]}”")
                        if not self._exclude_hud_from_capture:
                            self.bridge.clear_overlay_fx.emit()
                            time.sleep(0.025)
                        t0 = time.perf_counter()
                        pkt = rt.stream.grab(timeout_ms=25)
                        pil_img, screen_rect = pkt.crop_image(None)
                        clean_img, rmeta = privacy_guard.redact_frame(
                            pil_img, screen_rect, redact_passwords=self._privacy_redact_passwords, excluded_apps=self._excluded_apps, private_app=self._private_app
                        )
                        img_b64, _ = dxgi_capture.encode_image_b64(clean_img, target_width=cfg.visual_width, target_height=cfg.visual_height, jpeg_quality=cfg.jpeg_quality)
                        fg_hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
                        fg_win = win32_core.get_window_info(fg_hwnd) if fg_hwnd else None
                        fg_title = (fg_win or {}).get("title", "") or (fg_win or {}).get("process", "")
                        gres = active_planner.guide_visual(goal=goal, image_b64=img_b64, active_window=fg_title, model_override=preset.get("cloud_model"))
                        tot_ms = round((time.perf_counter() - t0) * 1000.0, 0)
                        self.bridge.metrics_updated.emit(f"{tot_ms:.0f}ms · GUIDE")
                        if gres.get("found") and gres.get("x") is not None and gres.get("y") is not None:
                            sx, sy = action_dsl.map_coords_to_screen(float(gres["x"]), float(gres["y"]), screen_rect, "norm1000")
                            self.bridge.show_guide_fx.emit(sx, sy, str(gres.get("shape", "arrow")), str(gres.get("label", goal[:26])), int(gres.get("w", 96)), int(gres.get("h", 42)))
                            expl = str(gres.get("explanation") or gres.get("label") or "Gösterdim")
                            self.bridge.state_changed.emit("idle", expl[:44])
                            self.bridge.show_reply.emit(expl)
                        else:
                            expl = str(gres.get("explanation") or "Ekranda bulunamadı")
                            self.bridge.state_changed.emit("idle", expl[:44])
                            self.bridge.show_reply.emit(expl)
                        telemetry.record_event(route="guide_byom", action=goal[:32], ok=bool(gres.get("found")), mode="guide", model=str(gres.get("model", "")), capture_ms=pkt.capture_ms, redact_ms=rmeta["redact_ms"], infer_ms=float(gres.get("wall_ms", 0)), total_ms=tot_ms)
                        return

                    history: list[str] = []
                    last_sig = ""
                    repeat_hits = 0

                    for turn in range(cfg.max_steps):
                        if run_cancel.is_set() or state.is_stopped():
                            break
                        self.bridge.state_changed.emit("thinking", f"“{goal}”")
                        if not self._exclude_hud_from_capture:
                            self.bridge.clear_overlay_fx.emit()
                            time.sleep(0.025)

                        t0 = time.perf_counter()
                        pkt = rt.stream.grab(timeout_ms=25)
                        pil_img, screen_rect = pkt.crop_image(None)
                        clean_img, rmeta = privacy_guard.redact_frame(
                            pil_img,
                            screen_rect,
                            redact_passwords=self._privacy_redact_passwords,
                            excluded_apps=self._excluded_apps,
                            private_app=self._private_app,
                        )
                        img_b64, em = dxgi_capture.encode_image_b64(
                            clean_img, target_width=cfg.visual_width, target_height=cfg.visual_height, jpeg_quality=cfg.jpeg_quality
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

                        steps, meta = active_planner.act_visual(
                            goal=goal,
                            image_b64=img_b64,
                            active_window=fg_title,
                            open_windows=vis_wins,
                            history=history,
                            model_override=preset.get("cloud_model"),
                            dom_preview=dom_preview,
                        )
                        turn_ms = round((time.perf_counter() - t0) * 1000.0, 0)
                        self.bridge.metrics_updated.emit(f"{turn_ms:.0f}ms · {model_label}")
                        _log_live(f"TURN {turn + 1} [{meta['model']} {cfg.visual_width}x{cfg.visual_height}] ({turn_ms:.0f}ms, api={meta['wall_ms']}ms, redact={rmeta['redacted_count']}, {em['bytes']//1024}KB) -> {secret_store.scrub_secrets(meta['raw'])[:220]}")
                        telemetry.record_event(route="byom", action=f"T{turn+1}:{goal[:20]}", ok=bool(steps), mode=op_mode, model=str(meta.get("model", "")), capture_ms=pkt.capture_ms, redact_ms=rmeta["redact_ms"], infer_ms=float(meta.get("wall_ms", 0)), total_ms=turn_ms)

                        if not steps:
                            self.bridge.state_changed.emit("idle", "Aksiyon üretilmedi")
                            break

                        # Parse full action chunk
                        chunk_ops: list[action_dsl.ActionOp] = []
                        for s_obj in steps:
                            chunk_ops.extend(action_dsl.parse_actions(json.dumps(s_obj, ensure_ascii=False), coord_mode="norm1000"))

                        if not chunk_ops:
                            break

                        # Anti-loop protection (ignore WAIT duration changes so identical repeated clicks are caught!)
                        cur_sig = "|".join(f"{o.op}:{o.args}" for o in chunk_ops if o.op not in ("DONE", "W", "SAY"))
                        if cur_sig and cur_sig == last_sig:
                            repeat_hits += 1
                            if repeat_hits >= 2:
                                _log_live(f"ANTI-LOOP stopping repeated chunk: {cur_sig}")
                                self.bridge.show_reply.emit("Aynı noktaya tıklama işe yaramadı, durdum — istersen hedefi biraz daha net söyle.")
                                break
                            history.append(
                                f"WARNING: Previous action ({cur_sig[:90]}) had NO visible effect! "
                                "Re-verify you used 0..999 NORMALIZED coordinates (NOT 1280x720 pixels) and try a DIFFERENT coordinate or keyboard shortcut!"
                            )
                        else:
                            last_sig = cur_sig
                            repeat_hits = 0

                        turn_done = False
                        quit_requested = False
                        for idx, op in enumerate(chunk_ops):
                            if run_cancel.is_set() or state.is_stopped():
                                break
                            if op.op == "DONE":
                                turn_done = True
                                break
                            if op.op == "SAY":
                                say_txt = str(op.args.get("text", "")).strip()
                                if say_txt:
                                    _log_live(f"  -> AI REPLY: {say_txt}")
                                    self.bridge.show_reply.emit(say_txt)
                                continue
                            if op.op == "QUIT_SELF":
                                quit_requested = True
                                turn_done = True
                                break

                            dec = gate.evaluate(op, active_window=fg_title)
                            if not dec.allowed:
                                _log_live(f"  [SAFETY GATE] blocked {op.op}: {dec.decision} ({dec.reason})")
                                self.bridge.state_changed.emit("idle", f"Engellendi: {dec.summary[:34]}")
                                self.bridge.show_reply.emit(f"Güvenlik kapısı engelledi: {dec.summary}")
                                turn_done = True
                                break
                            op_dry = dry or (dec.decision == "dry_run")

                            if op.op == "SMART_CLICK":
                                tgt = str(op.args.get("target", "")).strip()
                                btn_sc = str(op.args.get("button", "left")).lower()
                                clks_sc = max(1, int(op.args.get("clicks", 1)))
                                hi_sc = bool(op.args.get("high_res", False))
                                self.bridge.state_changed.emit("acting", f"Sniper · {tgt[:22]}")
                                sx_sc: int | None = None
                                sy_sc: int | None = None
                                tag_sc = "CLOUD"
                                # 1) Try warmed local RX 6700 XT 0.8B Hi-Res sniper if active (DS+0.8B mode)
                                if self._server_mgr is not None and self._running_local_key == "0.8B":
                                    try:
                                        s_cli = vlm_client.VLMClient(base_url=f"http://127.0.0.1:{self.port}/v1", model="holo-3.1-0.8b", timeout=12.0)
                                        sw_s, sh_s = (1600, 900) if hi_sc else (1280, 720)
                                        sc_b64, _ = dxgi_capture.encode_image_b64(clean_img, target_width=sw_s, target_height=sh_s, jpeg_quality=88)
                                        inf_s = s_cli.complete(
                                            system_prompt=_GROUNDER_SYSTEM_PROMPT,
                                            user_text=f"Find and click: {tgt}",
                                            image_b64=sc_b64,
                                            max_tokens=32,
                                            temperature=0.0,
                                            enable_thinking=False,
                                        )
                                        s_cli.close()
                                        p_ops = action_dsl.parse_actions(inf_s.text, coord_mode="norm1000")
                                        if p_ops and "x" in p_ops[0].args and "y" in p_ops[0].args:
                                            sx_sc, sy_sc = action_dsl.map_coords_to_screen(p_ops[0].args["x"], p_ops[0].args["y"], screen_rect, "norm1000")
                                            tag_sc = f"0.8B · {inf_s.wall_ms:.0f}ms"
                                    except Exception as exc_s:
                                        _log_live(f"  [SNIPER 0.8B warn] {exc_s}")
                                # 2) Fallback to active cloud planner (deepseek-v4.1-flash 1280x720)
                                if sx_sc is None or sy_sc is None:
                                    loc = active_planner.locate_visual(target=tgt, image_b64=img_b64, model_override=preset.get("cloud_model"))
                                    if loc.get("found") and loc.get("x") is not None and loc.get("y") is not None:
                                        sx_sc, sy_sc = action_dsl.map_coords_to_screen(float(loc["x"]), float(loc["y"]), screen_rect, "norm1000")
                                        tag_sc = f"DS4.1 · {float(loc.get('wall_ms', 0)):.0f}ms"
                                if sx_sc is not None and sy_sc is not None and not _is_inside_pill(sx_sc, sy_sc):
                                    self.safety.notify_agent_cursor(sx_sc, sy_sc, grace_sec=0.45)
                                    self.bridge.show_click_fx.emit(sx_sc, sy_sc, tag_sc, op_dry)
                                    if not op_dry:
                                        fast_input.fast_click(sx_sc, sy_sc, button=btn_sc, clicks=clks_sc)
                                    _log_live(f"  -> SMART_CLICK '{tgt}' ({tag_sc}) screen=({sx_sc}, {sy_sc})")
                                else:
                                    _log_live(f"  -> SMART_CLICK '{tgt}' not found")
                                continue

                            self.bridge.state_changed.emit("acting", f"{'DRY ' if op_dry else ''}{op.op}")
                            if op.op in ("L", "R", "D", "MID"):
                                sx, sy = action_dsl.map_coords_to_screen(op.args["x"], op.args["y"], screen_rect, op.coord_mode)
                                if _is_inside_pill(sx, sy):
                                    _log_live(f"  [GUARD] blocked self-click on pill at ({sx}, {sy})")
                                    continue
                                _log_live(f"  -> {op.op} screen=({sx}, {sy})")
                                self.safety.notify_agent_cursor(sx, sy, grace_sec=0.45)
                                self.bridge.show_click_fx.emit(sx, sy, f"{op.op} · {turn_ms:.0f}ms", op_dry)
                            elif op.op in ("DRAG", "DRAW"):
                                # Give mouse-takeover guard grace while drawing continuous strokes
                                self.safety.notify_agent_cursor(screen_rect["width"] // 2, screen_rect["height"] // 2, grace_sec=8.0)
                                _log_live(f"  -> {op.op} ({len(op.args.get('strokes', []))} strokes)")

                            if op.op == "W":
                                ms = int(op.args.get("ms", 1200))
                                _log_live(f"  -> WAIT {ms}ms")
                                dl = time.perf_counter() + ms / 1000.0
                                while time.perf_counter() < dl and not run_cancel.is_set() and not state.is_stopped():
                                    time.sleep(0.05)
                            else:
                                ex = rt.executor.execute_chunk(ops=[op], screen_rect=screen_rect, dry_run=op_dry)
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

                    if not run_cancel.is_set():
                        self.bridge.state_changed.emit("idle", f"Tamam · {model_label}")
                    return

                # ---- PATH B: 100% Local RX 6700 XT Mode (0.8B / 4B) ----
                assert reflex is not None
                history = []
                last_sig = ""
                repeat_hits = 0
                for step_idx in range(cfg.max_steps):
                    if run_cancel.is_set() or state.is_stopped():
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
                    clean_img, rmeta = privacy_guard.redact_frame(
                        pil_img,
                        screen_rect,
                        redact_passwords=self._privacy_redact_passwords,
                        excluded_apps=self._excluded_apps,
                        private_app=self._private_app,
                    )
                    image_b64, _ = dxgi_capture.encode_image_b64(
                        clean_img, target_width=cfg.visual_width, target_height=cfg.visual_height, jpeg_quality=cfg.jpeg_quality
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

                    if run_cancel.is_set():
                        break

                    inf = reflex.complete(
                        system_prompt=_NATIVE_JSON_SYSTEM_PROMPT,
                        user_text=user_prompt,
                        image_b64=image_b64,
                        max_tokens=cfg.max_reflex_tokens,
                        temperature=0.0,
                        enable_thinking=False,
                    )
                    if run_cancel.is_set():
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
                    approved_ops: list[action_dsl.ActionOp] = []
                    op_dry = dry
                    for op in ops:
                        dec = gate.evaluate(op, active_window=fg_title)
                        if not dec.allowed:
                            _log_live(f"  [SAFETY GATE] blocked local {op.op}: {dec.decision}")
                            self.bridge.state_changed.emit("idle", f"Engellendi: {dec.summary[:34]}")
                            break
                        if dec.decision == "dry_run":
                            op_dry = True
                        approved_ops.append(op)
                    if not approved_ops:
                        break
                    for op in approved_ops:
                        if op.op in ("L", "R", "D", "MID"):
                            sx, sy = action_dsl.map_coords_to_screen(op.args["x"], op.args["y"], screen_rect, op.coord_mode)
                            _log_live(f"  -> {op.op} screen=({sx}, {sy})")
                            self.safety.notify_agent_cursor(sx, sy, grace_sec=0.45)
                            self.bridge.show_click_fx.emit(sx, sy, f"{op.op} · {step_ms:.0f}ms", op_dry)

                    exec_res = rt.executor.execute_chunk(ops=approved_ops, screen_rect=screen_rect, dry_run=op_dry)
                    telemetry.record_event(route="local_vlm", action=approved_ops[0].op, ok=bool(exec_res.get("ok")), mode=op_mode, model=model_label, capture_ms=pkt.capture_ms, redact_ms=rmeta["redact_ms"], infer_ms=float(inf.wall_ms), total_ms=step_ms)
                    history.append(f"Step {step_idx + 1}: {inf.text}")
                    if exec_res["done"] or dry:
                        break
                    time.sleep(0.25)

                if not run_cancel.is_set():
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
        self.gemini_planner.close()
        self.overlay.close()
        with self._server_lock:
            if self._server_mgr is not None:
                self._server_mgr.stop()
                self._server_mgr = None
        super().closeEvent(event)


def launch_skydive_ui(
    model: str = "DS-4.1",
    whisper_model: str = "auto",
    port: int = 8081,
    dry_run: bool = False,
    planner_provider: str | None = None,
    planner_url: str | None = None,
    planner_model: str | None = None,
    planner_key: str | None = None,
    gemini_key: str | None = None,
    gemini_model: str | None = None,
    cdp_port: int = 9222,
    record_dir: str | None = None,
    use_running_server: bool = False,
    demo: bool = False,
    operating_mode: str | None = None,
) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    # Prevent accidental exit when overlay hides or tool windows transition; only × quits app
    app.setQuitOnLastWindowClosed(False)
    win = SkydivePillWindow(
        initial_model=model,
        whisper_model=whisper_model,
        port=port,
        dry_run=dry_run,
        planner_provider=planner_provider,
        planner_url=planner_url,
        planner_model=planner_model,
        planner_key=planner_key,
        gemini_key=gemini_key,
        gemini_model=gemini_model,
        cdp_port=cdp_port,
        record_dir=Path(record_dir) if record_dir else None,
        use_running_server=use_running_server,
        demo=demo,
        operating_mode=operating_mode,
    )
    win.show()
    return int(app.exec())
