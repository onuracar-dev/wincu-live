"""True Bidirectional Real-Time Computer-Use Engine over Google Gemini Live WebSocket (Audio + DXGI Video + Tool Calling)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import io
import os
from pathlib import Path
import queue
import re
import threading
import time
from typing import Any, Callable

import numpy as np

from .. import state, win32_core
from . import (
    action_dsl,
    dxgi_capture,
    fast_input,
    live_dom_uia,
    privacy_guard,
    safety_gate,
    secret_store,
    telemetry,
    vlm_client,
    voice_engine,
)

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_GEMINI_ENV = ROOT / ".cu_state" / "gemini.env"

LIVE_MODEL_CANDIDATES = [
    "gemini-4-live",
    "gemini-3.8-live",
    "gemini-2.5-flash-native-audio-preview-12-2025",
    "gemini-live-2.5-flash-native-audio",
    "gemini-2.5-flash-native-audio",
    "gemini-2.0-flash-live-001",
]

_SNIPER_SYSTEM_PROMPT = (
    "You are a precision UI element locator on a Windows 11 1920x1080 screen.\n"
    "Locate the EXACT center of the requested UI element in the screenshot.\n"
    'Output ONLY ONE compact JSON object with normalized 0..999 coordinates (0,0 top-left; 999,999 bottom-right):\n'
    '{"action":"click","x":500,"y":300}\n'
    'If the element is NOT visible on screen, output: {"action":"not_found"}\n'
    "No markdown, no explanation."
)

GEMINI_LIVE_SYSTEM_PROMPT = """You are Skydive Live, a real-time Windows 11 voice + video computer-use assistant.
You receive a CONTINUOUS 2 FPS live video stream of the user's 1920x1080 desktop and live voice audio (Turkish or English).
NOTE: The Windows Taskbar is at the bottom (y >= 955). Browser/YouTube player bars sit ABOVE it (y ≈ 900..948). NEVER click y >= 955 unless targeting the Windows Taskbar!

ROUTING RULES (FAST REFLEX vs CLOSED-LOOP AUTONOMOUS AGENT):
1. INSTANT 1-STEP REFLEXES (0 ms overhead — execute directly!):
   - Single simple commands: "Chrome aç" (`open_app`), "YouTube'a git" (`open_url`), "Blender'ı kapat" (`close_window`), "Kaydetmeden kapat" (`close_window(target=..., force=True)`), "Müziği durdur/devam et" (`press_key('media_play_pause')`), "Sesi aç/kıs", "Sekmeyi kapat" (`hotkey(['ctrl','w'])`), "Aşağı kaydır" (`scroll`), clicking ONE clear button (`smart_click`), typing text (`type_text`), or simple chat.
2. MULTI-STEP (2 to 15+ CHAINED TASKS) & PRO-APP / PRECISION TASKS -> ALWAYS CALL `run_task(goal=...)`!
   - Whenever the user asks for:
     * 2 or more chained steps in one request (e.g. "YouTube Music'i aç, My Way çal ve 2. dakikaya al", "Blender aç ve 4 tane küre yap", or any 3–10 step workflow),
     * ANY Blender 3D / Unreal Engine / Photoshop / CAD editing (adding/deleting/moving 3D meshes, modifying scenes, clearing cubes),
     * Seeking a song/video to a specific timestamp ("ortasına al", "dakika 2'ye al", "1 dakika ileri sar"),
     * Drawing on a canvas ("uçak çiz"),
     * OR whenever a direct reflex attempt failed once (e.g. user says "sarmadın", "silemedin", "olmadı")!
   - Call `run_task(goal="<complete, crystal-clear description of everything the user asked>")`!
   - `run_task` runs a closed-loop 1-pixel visual verification agent that checks the real screen after EVERY step and won't stop until ALL steps visibly succeed!
   - NEVER fire 5–15 blind tool calls in a single batch! Delegate multi-step jobs to `run_task`!
3. PRECISION SINGLE CLICKS (`smart_click`):
   - For any single small button/dialog/icon/link, use `smart_click(target="...")` (uses instant UIA or 440ms local RX 6700 XT 0.8B sniper).
   - Desktop icons ALWAYS require `clicks=2` (double-click).
4. CLOSING APPS:
   - Normal close: `close_window(target="...")`.
   - User says "don't save / kaydetmeden kapat / zorla kapat" OR a Save/Leave Site dialog blocks closing: `close_window(target="...", force=True)` (<3 ms!).
5. GUIDE MODE & VISUAL POINTER (`guide_point`):
   - If the user asks "nerede bu buton? / göster / how do I ...?" OR if you receive `guide_mode_read_only`, NEVER click or type — call `guide_point(x, y, shape="arrow"|"circle"|"box", label="...")` to draw a glowing pointer/circle/callout right on the screen!
6. SAFETY & ANTI-HALLUCINATION:
   - NEVER click the dark obsidian floating dots dock at the TOP CENTER of the screen (`y <= 60`).
   - NEVER close Antigravity or Skydive Turbo's console window.
   - If the user says "close yourself" / "kendini kapat", call `quit_self`.
   - If audio is unclear or just a statement (not a request), DO NOT press random hotkeys (like Ctrl+L / Ctrl+C)! Just ask briefly "Efendim?".
   - NEVER say "Yaptım / Sildim / Sardım" unless verified by the tool result & updated screen! Keep spoken replies ultra-brief (2–5 words)."""


_UI_ROLE_NOISE_RE = re.compile(
    r"\b(button|btn|icon|tab|link|menu\s*item|menuitem|menu|checkbox|radio|field|input|box|control|butonu|buton|dugmesi|düğmesi|ikonu|sekmesi)\b",
    re.IGNORECASE,
)


def _match_uia_element(
    elements: list[dict[str, Any]],
    target: str,
    is_inside_pill: Callable[[int, int], bool] | None = None,
) -> dict[str, Any] | None:
    """Fast deterministic matcher for Tier-1 UIA/CDP elements (<1 ms, 0 px error; never confuses 'Don't Save' with 'Save')."""
    q_raw = target.strip().lower()
    if not q_raw:
        return None
    q = re.sub(r"\s+", " ", _UI_ROLE_NOISE_RE.sub(" ", q_raw)).strip() or q_raw
    q_toks = [t for t in re.split(r"[\W_]+", q) if t]
    interactive_types = {"button", "menuitem", "tab", "tabitem", "hyperlink", "link", "checkbox", "radiobutton", "edit", "combobox", "listitem", "a", "input"}

    best_el: dict[str, Any] | None = None
    best_score = 0.0
    for el in elements:
        name = str(el.get("name") or "").strip()
        if not name:
            continue
        rect = el.get("rect") or {}
        if int(rect.get("width", 0)) <= 0 or int(rect.get("height", 0)) <= 0:
            continue
        center = el.get("center")
        if not isinstance(center, (list, tuple)) or len(center) < 2:
            continue
        cx, cy = int(center[0]), int(center[1])
        if is_inside_pill and is_inside_pill(cx, cy):
            continue

        nl = name.lower()
        n_toks = set(t for t in re.split(r"[\W_]+", nl) if t)
        score = 0.0
        if nl == q or nl == q_raw:
            score = 1.0
        elif len(q) >= 2 and q in nl:
            score = 0.88 - min(0.16, (len(nl) - len(q)) * 0.004)
        elif q_toks and n_toks and all(t in n_toks for t in q_toks):
            score = 0.82 - min(0.10, max(0, len(n_toks) - len(q_toks)) * 0.02)

        if score > 0.0:
            et = str(el.get("type") or "").lower()
            if et in interactive_types:
                score += 0.04
            if score > best_score:
                best_score = score
                best_el = el

    return best_el if best_score >= 0.78 else None


def ensure_gemini_env_template() -> Path:
    DEFAULT_GEMINI_ENV.parent.mkdir(parents=True, exist_ok=True)
    if not DEFAULT_GEMINI_ENV.exists():
        DEFAULT_GEMINI_ENV.write_text(
            "# Google AI Studio Gemini Live API ayarlari (lokal, git'e gitmez)\n"
            "# Key'i asagiya yapistirip kaydetmen yeterli:\n"
            "GEMINI_API_KEY=\n"
            "# Bos birakirsan hesabindaki en yeni Live modeli otomatik secilir:\n"
            "GEMINI_LIVE_MODEL=\n",
            encoding="utf-8",
        )
    return DEFAULT_GEMINI_ENV


def load_gemini_config(explicit_key: str | None = None, explicit_model: str | None = None) -> dict[str, str]:
    ensure_gemini_env_template()
    settings = secret_store.load_settings()
    env_vals: dict[str, str] = {}
    if DEFAULT_GEMINI_ENV.exists():
        for raw_line in DEFAULT_GEMINI_ENV.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env_vals[k.strip()] = v.strip().strip('"').strip("'")

    api_key = secret_store.get_secret("gemini", explicit=explicit_key) or env_vals.get("GEMINI_API_KEY", "").strip()
    model = (
        (explicit_model or "").strip()
        or str(settings.get("live_model") or "").strip()
        or os.environ.get("GEMINI_LIVE_MODEL", "").strip()
        or env_vals.get("GEMINI_LIVE_MODEL", "").strip()
    )
    return {"api_key": api_key, "model": model}


def discover_live_models(api_key: str, preferred_model: str = "") -> list[str]:
    """Return ordered list of Live-capable Gemini model IDs to try on the user's API key."""
    ordered: list[str] = []
    if preferred_model:
        ordered.append(preferred_model.removeprefix("models/"))
    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        discovered: list[str] = []
        for m in client.models.list():
            name = (getattr(m, "name", "") or "").removeprefix("models/")
            actions = [str(a).lower() for a in (getattr(m, "supported_actions", None) or [])]
            if any("bidigeneratecontent" in a for a in actions) or "live" in name.lower() or "native-audio" in name.lower():
                discovered.append(name)
        # Prefer newest known live models first, then any other discovered live model
        for pref in LIVE_MODEL_CANDIDATES:
            for d in discovered:
                if d == pref or d.startswith(pref):
                    if d not in ordered:
                        ordered.append(d)
        for d in discovered:
            if d not in ordered:
                ordered.append(d)
    except Exception:
        pass

    for fallback in LIVE_MODEL_CANDIDATES:
        if fallback not in ordered:
            ordered.append(fallback)
    return ordered


def _build_tool_declarations() -> list[dict[str, Any]]:
    """Gemini Live function declarations covering Win32 OS fast-path, waiting, vision clicking, typing, and drawing."""
    return [
        {
            "function_declarations": [
                {
                    "name": "guide_point",
                    "description": "Draw a non-intrusive glowing Guide overlay (arrow, circle, or box with callout label) on screen to show the user where to click WITHOUT touching mouse or keyboard. Required in GUIDE mode or when the user asks 'where is ... / göster'.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "x": {"type": "INTEGER", "description": "Target center X in 0..999 coords"},
                            "y": {"type": "INTEGER", "description": "Target center Y in 0..999 coords"},
                            "shape": {"type": "STRING", "description": "arrow, circle, or box"},
                            "label": {"type": "STRING", "description": "Short helpful callout text"},
                            "w": {"type": "INTEGER", "description": "Optional box width in pixels"},
                            "h": {"type": "INTEGER", "description": "Optional box height in pixels"},
                        },
                        "required": ["x", "y"],
                    },
                },
                {
                    "name": "minimize_window",
                    "description": "Minimize an open window to the taskbar instantly via Win32 ShowWindow.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"target": {"type": "STRING"}},
                        "required": ["target"],
                    },
                },
                {
                    "name": "maximize_window",
                    "description": "Maximize an open window instantly via Win32 ShowWindow.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"target": {"type": "STRING"}},
                        "required": ["target"],
                    },
                },
                {
                    "name": "run_task",
                    "description": "Autonomous closed-loop multi-step visual agent (1-pixel accuracy, verifies screenshot after EVERY step). ALWAYS use this for: (1) any 2 to 15+ chained steps in one request, (2) Blender 3D / Unreal / Photoshop operations, (3) exact YouTube/YouTube Music timestamp seeking, (4) drawing, or (5) when a single reflex attempt failed!",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "goal": {"type": "STRING", "description": "Full detailed description of ALL steps the user requested (include exact numbers, targets, timestamps, app names)"},
                            "max_steps": {"type": "INTEGER", "description": "Max visual verification turns (default 14, up to 24 for long 5-10 step workflows)"},
                        },
                        "required": ["goal"],
                    },
                },
                {
                    "name": "smart_click",
                    "description": "Precision single-target sniper click (instant Win32/UIA or 440ms local RX 6700 XT Holo-3.1-0.8B sniper). Use for clicking ONE specific button/icon/dialog/link.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "target": {"type": "STRING", "description": "Exact label or clear visual description of the button/icon to click, e.g. \"Don't Save button\", \"Play button\""},
                            "button": {"type": "STRING", "description": "left, right, or middle (default left)"},
                            "clicks": {"type": "INTEGER", "description": "1 for single click, 2 for double click"},
                            "high_res": {"type": "BOOLEAN", "description": "Set true for tiny checkboxes/icons (<20px) to use 1280x720 precision"},
                        },
                        "required": ["target"],
                    },
                },
                {
                    "name": "ask_expert",
                    "description": "Quick read-only consultation with System-2 specialist on current screen without executing actions (prefer run_task when you want multi-step actions actually executed and verified!).",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "task": {"type": "STRING", "description": "Question or diagnosis request about the current screen"},
                        },
                        "required": ["task"],
                    },
                },
                {
                    "name": "move_mouse",
                    "description": "Hover mouse cursor at normalized 0..999 coordinates without clicking (useful to focus Blender 3D Viewport or hover menus).",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "x": {"type": "INTEGER"},
                            "y": {"type": "INTEGER"},
                        },
                        "required": ["x", "y"],
                    },
                },
                {
                    "name": "click",
                    "description": "Direct fast click at normalized 0..999 coordinates (best for large areas like viewports/canvases; use smart_click for small buttons/dialogs).",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "x": {"type": "INTEGER", "description": "Horizontal coordinate 0..999"},
                            "y": {"type": "INTEGER", "description": "Vertical coordinate 0..999"},
                            "button": {"type": "STRING", "description": "left, right, or middle"},
                            "clicks": {"type": "INTEGER", "description": "1 for single click, 2 for double click"},
                        },
                        "required": ["x", "y"],
                    },
                },
                {
                    "name": "drag",
                    "description": "Drag mouse smoothly from (x1,y1) to (x2,y2) in normalized 0..999 coords.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "x1": {"type": "INTEGER"},
                            "y1": {"type": "INTEGER"},
                            "x2": {"type": "INTEGER"},
                            "y2": {"type": "INTEGER"},
                            "button": {"type": "STRING"},
                        },
                        "required": ["x1", "y1", "x2", "y2"],
                    },
                },
                {
                    "name": "draw_strokes",
                    "description": "Draw multiple smooth polylines on a drawing canvas. Each stroke is a list of [x, y] pairs in 0..999 coords.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "strokes": {
                                "type": "ARRAY",
                                "items": {
                                    "type": "ARRAY",
                                    "items": {"type": "ARRAY", "items": {"type": "INTEGER"}},
                                },
                            }
                        },
                        "required": ["strokes"],
                    },
                },
                {
                    "name": "type_text",
                    "description": "Type Unicode text (Turkish/English safe) into the currently focused field.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "text": {"type": "STRING"},
                            "enter": {"type": "BOOLEAN", "description": "Press Enter after typing"},
                        },
                        "required": ["text"],
                    },
                },
                {
                    "name": "press_key",
                    "description": "Press a single key 1 or more times (enter, space, esc, tab, left, right, up, down, f1..f12, delete, backspace, numpad_0..9, numpad_plus, numpad_minus, media_play_pause, media_next, volume_up, volume_down, volume_mute).",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "key": {"type": "STRING"},
                            "count": {"type": "INTEGER", "description": "How many times to press (default 1)"},
                        },
                        "required": ["key"],
                    },
                },
                {
                    "name": "hotkey",
                    "description": "Press a keyboard shortcut combination, e.g. keys=['ctrl','n'] or ['win','d'] or ['ctrl','t'].",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "keys": {"type": "ARRAY", "items": {"type": "STRING"}},
                        },
                        "required": ["keys"],
                    },
                },
                {
                    "name": "scroll",
                    "description": "Scroll mouse wheel (positive up, negative down, e.g. -400).",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"amount": {"type": "INTEGER"}},
                        "required": ["amount"],
                    },
                },
                {
                    "name": "open_app",
                    "description": "Launch a Windows app (e.g. 'Visual Studio Code', 'chrome', 'blender', 'notepad', 'steam', 'calc'). Follow with wait_window before typing/hotkeys!",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"name": {"type": "STRING"}},
                        "required": ["name"],
                    },
                },
                {
                    "name": "open_url",
                    "description": "Open a URL directly in the default web browser (e.g. 'https://music.youtube.com', 'https://jspaint.app').",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"url": {"type": "STRING"}},
                        "required": ["url"],
                    },
                },
                {
                    "name": "wait_window",
                    "description": "Dynamically wait until a window matching title/process appears, is focused, and settles on screen (use after open_app or open_url so slow apps like VS Code or Blender finish loading!).",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "target": {"type": "STRING", "description": "Window title or process substring, e.g. 'Visual Studio Code', 'Blender', 'YouTube'"},
                            "timeout_sec": {"type": "NUMBER", "description": "Max seconds to wait (default 12)"},
                        },
                        "required": ["target"],
                    },
                },
                {
                    "name": "focus_window",
                    "description": "Bring an already open or minimized window to the foreground.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"target": {"type": "STRING"}},
                        "required": ["target"],
                    },
                },
                {
                    "name": "close_window",
                    "description": "Close an open window instantly via Win32 WM_CLOSE, or force-terminate immediately (force=true) when the user says don't save / force close / kaybetmeden kapat. Never closes Antigravity or Skydive itself.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "target": {"type": "STRING"},
                            "force": {"type": "BOOLEAN", "description": "Set true ONLY to discard unsaved changes / force-close without Save dialog"},
                        },
                        "required": ["target"],
                    },
                },
                {
                    "name": "list_windows",
                    "description": "List currently open visible windows on the desktop.",
                    "parameters": {"type": "OBJECT", "properties": {}},
                },
                {
                    "name": "hold_key",
                    "description": "Hold a game key (w, a, s, d, space, shift) for duration_ms.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "key": {"type": "STRING"},
                            "ms": {"type": "INTEGER"},
                        },
                        "required": ["key", "ms"],
                    },
                },
                {
                    "name": "relative_move",
                    "description": "Relative 3D mouse camera delta (dx, dy) for games/3D viewports.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "dx": {"type": "INTEGER"},
                            "dy": {"type": "INTEGER"},
                            "steps": {"type": "INTEGER"},
                        },
                        "required": ["dx", "dy"],
                    },
                },
                {
                    "name": "quit_self",
                    "description": "Close Skydive Turbo itself ONLY when the user explicitly asks you to close yourself.",
                    "parameters": {"type": "OBJECT", "properties": {}},
                },
            ]
        }
    ]


class _AudioPlayer24k:
    """Non-blocking 24 kHz PCM16 speaker playback queue with instant barge-in flush."""

    def __init__(self) -> None:
        self._q: queue.Queue[bytes] = queue.Queue(maxsize=256)
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._stream: Any = None
        self.muted = False
        self._last_played_ts: float = 0.0

    def is_speaking_recently(self, tail_sec: float = 0.35) -> bool:
        if self.muted:
            return False
        with self._lock:
            has_audio = bool(self._buf) or not self._q.empty()
        return has_audio or (time.monotonic() - self._last_played_ts) < tail_sec

    def start(self) -> None:
        if self._stream is not None:
            return
        try:
            import sounddevice as sd

            def _cb(outdata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
                need_bytes = frames * 2  # int16 mono
                with self._lock:
                    while len(self._buf) < need_bytes:
                        try:
                            self._buf.extend(self._q.get_nowait())
                        except queue.Empty:
                            break
                    if len(self._buf) >= need_bytes:
                        chunk = bytes(self._buf[:need_bytes])
                        del self._buf[:need_bytes]
                        self._last_played_ts = time.monotonic()
                    else:
                        if self._buf:
                            self._last_played_ts = time.monotonic()
                        chunk = bytes(self._buf) + b"\x00" * (need_bytes - len(self._buf))
                        self._buf.clear()
                arr = np.frombuffer(chunk, dtype=np.int16).reshape((frames, 1))
                outdata[:] = arr

            self._stream = sd.OutputStream(
                samplerate=24000,
                channels=1,
                dtype="int16",
                blocksize=480,  # 20 ms
                callback=_cb,
            )
            self._stream.start()
        except Exception:
            self._stream = None

    def push(self, pcm24k_bytes: bytes) -> None:
        if self.muted or not pcm24k_bytes:
            return
        self._last_played_ts = time.monotonic()
        if self._stream is None:
            self.start()
        try:
            self._q.put_nowait(pcm24k_bytes)
        except queue.Full:
            pass

    def flush(self) -> None:
        with self._lock:
            self._buf.clear()
            while True:
                try:
                    self._q.get_nowait()
                except queue.Empty:
                    break

    def close(self) -> None:
        self.flush()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None


class GeminiLiveEngine:
    """
    Persistent Bidirectional Gemini Live Session:
      - Streams live WASAPI 16 kHz PCM audio (20 ms chunks, ZERO Whisper!)
      - Streams live DXGI 1920x1080 -> 960x540 desktop JPEG frames continuously (~1.2 FPS + instant post-action frame!)
      - Executes tool_calls via wincu-turbo Win32 / DXGI / draw_strokes / dynamic wait_window
      - Plays back Gemini Live voice audio (optional, mutable) with instant barge-in flush!
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        video_width: int = 960,
        video_height: int = 540,
        video_fps: float = 2.0,
        dry_run: bool = False,
        speaker_muted: bool = False,
        sniper_url: str | None = None,
        planner: Any | None = None,
        cdp_port: int = 9222,
    ) -> None:
        cfg = load_gemini_config(api_key, model)
        self._api_key = cfg["api_key"]
        self.preferred_model = cfg["model"]
        self.active_model = ""
        self.video_width = video_width
        self.video_height = video_height
        self.video_fps = video_fps
        self.dry_run = dry_run
        self.operating_mode = "dry_run" if dry_run else "drive"  # drive | guide | dry_run
        self.safety_level = "auto"  # safe | auto | turbo
        self.hud_excluded_from_capture = True
        self.privacy_redact_passwords = True
        self.private_app = ""
        self.excluded_apps: list[str] = []
        self._sniper_url: str | None = sniper_url
        self._sniper_lock = threading.Lock()
        self.planner = planner
        self.cdp_port = cdp_port
        self._resume_handle: str | None = None

        self._running = False
        self._mic_enabled = True
        self._stop_ev = threading.Event()
        self._task_cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._text_q: queue.Queue[str] = queue.Queue()
        self._force_frame_ev = threading.Event()

        self._player = _AudioPlayer24k()
        self._player.muted = speaker_muted

        # Callbacks wired by SkydivePillWindow
        self.on_state: Callable[[str, str], None] | None = None
        self.on_level: Callable[[float], None] | None = None
        self.on_metrics: Callable[[str], None] | None = None
        self.on_click_fx: Callable[[int, int, str, bool], None] | None = None
        self.on_guide_fx: Callable[[int, int, str, str, int, int], None] | None = None
        self.on_clear_overlay: Callable[[], None] | None = None
        self.on_notify_cursor: Callable[[int, int, float], None] | None = None
        self.on_set_agent_active: Callable[[bool], None] | None = None
        self.on_is_inside_pill: Callable[[int, int], bool] | None = None
        self.on_confirm_risk: Callable[[safety_gate.RiskDecision], bool] | None = None
        self.on_quit_self: Callable[[], None] | None = None
        self.on_log: Callable[[str], None] | None = None
        self.reload_settings()

    def reload_settings(self) -> None:
        cfg = load_gemini_config(self._api_key or None, self.preferred_model or None)
        if not self._api_key:
            self._api_key = cfg["api_key"]
        st = secret_store.load_settings()
        self.operating_mode = "dry_run" if self.dry_run else str(st.get("operating_mode", "drive"))
        self.safety_level = str(st.get("safety_level", "auto"))
        self.privacy_redact_passwords = bool(st.get("privacy_redact_passwords", True))
        self.private_app = str(st.get("private_app", "") or "")
        self.excluded_apps = list(st.get("excluded_apps") or [])
        self.hud_excluded_from_capture = bool(st.get("exclude_hud_from_capture", True))

    def reload_api_key(self) -> None:
        cfg = load_gemini_config()
        self._api_key = cfg["api_key"]
        self.preferred_model = cfg["model"]

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def mic_enabled(self) -> bool:
        return self._mic_enabled

    def set_mic_enabled(self, enabled: bool) -> None:
        self._mic_enabled = enabled
        self._emit_state("listening" if enabled else "idle", "Canlı dinliyorum…" if enabled else "Mikrofon kapalı (Ctrl+Space)")

    def set_speaker_muted(self, muted: bool) -> None:
        self._player.muted = muted
        if muted:
            self._player.flush()

    def set_sniper_url(self, url: str | None) -> None:
        with self._sniper_lock:
            self._sniper_url = url.rstrip("/") if url else None

    def cancel_active_task(self) -> None:
        """Immediately abort any running closed-loop run_task workflow (on 2x Esc, mouse grab, or Stop)."""
        self._task_cancel.set()

    def send_text(self, text: str) -> None:
        """Inject a typed command straight into the live bidirectional session."""
        if text.strip():
            self._text_q.put(text.strip())

    def _log(self, msg: str) -> None:
        if self.on_log:
            try:
                self.on_log(msg)
            except Exception:
                pass

    def _emit_state(self, st: str, subtitle: str) -> None:
        if self.on_state:
            try:
                self.on_state(st, subtitle)
            except Exception:
                pass

    def start(self) -> bool:
        if self._running:
            return True
        if not self.is_configured:
            self._emit_state("stopped", "GEMINI_API_KEY eksik (.cu_state/gemini.env)")
            self._log(f"GEMINI LIVE OFF: key eksik -> {DEFAULT_GEMINI_ENV}")
            return False
        self._stop_ev.clear()
        self._running = True
        self._thread = threading.Thread(target=self._run_thread, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_ev.set()
        self._running = False
        self._player.close()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._thread = None

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._live_main())
        except Exception as exc:
            self._log(f"GEMINI LIVE FATAL: {type(exc).__name__}: {exc}")
            self._emit_state("stopped", f"Live hata: {str(exc)[:38]}")
        finally:
            self._running = False
            self._player.close()
            try:
                loop.close()
            except Exception:
                pass

    async def _live_main(self) -> None:
        from google import genai
        from google.genai import types

        self._emit_state("booting", "Gemini Live bağlanıyor…")
        models = discover_live_models(self._api_key, self.preferred_model)
        self._log(f"GEMINI LIVE candidates: {models[:5]}")
        client = genai.Client(api_key=self._api_key, http_options={"api_version": "v1beta"})

        def _build_live_config() -> Any:
            kwargs: dict[str, Any] = {
                "response_modalities": ["AUDIO"],
                "system_instruction": types.Content(parts=[types.Part(text=GEMINI_LIVE_SYSTEM_PROMPT)]),
                "tools": _build_tool_declarations(),
                "input_audio_transcription": types.AudioTranscriptionConfig(),
                "output_audio_transcription": types.AudioTranscriptionConfig(),
            }
            if hasattr(types, "ContextWindowCompressionConfig") and hasattr(types, "SlidingWindow"):
                kwargs["context_window_compression"] = types.ContextWindowCompressionConfig(
                    sliding_window=types.SlidingWindow()
                )
            if hasattr(types, "SessionResumptionConfig"):
                kwargs["session_resumption"] = types.SessionResumptionConfig(handle=self._resume_handle)
            return types.LiveConnectConfig(**kwargs)

        # First connect to the best available Live model, then stay pinned to it with clean auto-reconnect
        # (prevents silent downgrades to older models like gemini-3.8-live after a transient network drop!)
        pinned_model: str | None = None
        last_err: Exception | None = None
        while not self._stop_ev.is_set():
            try_models = [pinned_model] if pinned_model else models[:6]
            connected_once = False
            for mdl in try_models:
                if self._stop_ev.is_set() or not mdl:
                    return
                try:
                    self._log(f"GEMINI LIVE connecting -> {mdl} ...")
                    async with client.aio.live.connect(model=mdl, config=_build_live_config()) as session:
                        pinned_model = mdl
                        connected_once = True
                        self.active_model = mdl
                        self._log(f"GEMINI LIVE CONNECTED: {mdl} (DXGI {self.video_width}x{self.video_height} @ {self.video_fps} FPS change-gated + WASAPI 16kHz)")
                        self._emit_state("listening" if self._mic_enabled else "idle", f"Canlı ({mdl.split('-')[1] if '-' in mdl else mdl}) · Konuş!")
                        if self.on_metrics:
                            self.on_metrics(f"LIVE · {mdl[:16]}")
                        await self._session_loops(session, types)
                        if self._stop_ev.is_set():
                            return
                        self._log(f"GEMINI LIVE session ended cleanly -> reconnecting to {pinned_model} ...")
                        break
                except Exception as exc:
                    last_err = exc
                    self._log(f"GEMINI LIVE model '{mdl}' error: {type(exc).__name__}: {secret_store.scrub_secrets(str(exc), [self._api_key])[:180]}")
                    if "401" in str(exc) or "403" in str(exc) or "API_KEY_INVALID" in str(exc):
                        raise RuntimeError("API key reddedildi.") from exc
                    if pinned_model:
                        break
            if self._stop_ev.is_set():
                return
            if pinned_model:
                self._emit_state("booting", "Yeniden bağlanıyor…")
                await asyncio.sleep(0.9 if connected_once else 2.0)
                continue
            raise RuntimeError(f"Hiçbir Live model bağlanamadı: {last_err}")

    async def _session_loops(self, session: Any, types: Any) -> None:
        stream = dxgi_capture.TurboScreenStream(prefer_dxgi=True)
        uia_cache = live_dom_uia.LiveUIACache(ttl_ms=450.0, uia_timeout_ms=130.0)
        cdp = live_dom_uia.CDPClient(port=self.cdp_port, timeout=0.05)
        executor = action_dsl.ActionChunkExecutor(stream=stream, cdp=cdp, uia_cache=uia_cache)
        screen_rect_ref = [{"x": 0, "y": 0, "width": 1920, "height": 1080}]
        sniper_client_ref: list[vlm_client.VLMClient | None] = [None]
        sniper_client_url_ref: list[str] = [""]
        cdp_probe_state: dict[str, Any] = {"ts": 0.0, "avail": False}

        def _is_cdp_ready_cached() -> bool:
            now = time.monotonic()
            if (now - float(cdp_probe_state["ts"])) > 10.0:
                cdp_probe_state["avail"] = cdp.is_available()
                cdp_probe_state["ts"] = now
            return bool(cdp_probe_state["avail"])

        def _get_sniper_client() -> vlm_client.VLMClient | None:
            with self._sniper_lock:
                url = self._sniper_url
            if not url:
                return None
            if sniper_client_ref[0] is None or sniper_client_url_ref[0] != url:
                if sniper_client_ref[0] is not None:
                    try:
                        sniper_client_ref[0].close()
                    except Exception:
                        pass
                sniper_client_ref[0] = vlm_client.VLMClient(base_url=url, model="holo-3.1-0.8b", timeout=12.0)
                sniper_client_url_ref[0] = url
            return sniper_client_ref[0]

        def _capture_redacted() -> tuple[Any, dict[str, int], dict[str, Any], float, bool]:
            """Grab DXGI frame + pre-JPEG password blackout / Private Single-App masking."""
            if not self.hud_excluded_from_capture and self.on_clear_overlay:
                self.on_clear_overlay()
                time.sleep(0.025)
            pkt = stream.grab(timeout_ms=25)
            pil_img, srect = pkt.crop_image(None)
            screen_rect_ref[0] = srect
            clean_img, rmeta = privacy_guard.redact_frame(
                pil_img,
                srect,
                redact_passwords=self.privacy_redact_passwords,
                excluded_apps=self.excluded_apps,
                private_app=self.private_app,
            )
            return clean_img, srect, rmeta, pkt.capture_ms, bool(getattr(pkt, "has_change", True))

        async def _video_sender() -> None:
            interval = max(0.25, 1.0 / max(0.2, self.video_fps))
            heartbeat = 4.0
            last_sent = 0.0
            first_frame = True
            while not self._stop_ev.is_set():
                forced = self._force_frame_ev.is_set()
                now = time.monotonic()
                if forced or first_frame or (now - last_sent) >= interval:
                    self._force_frame_ev.clear()
                    try:
                        clean_img, _srect, _rmeta, _cap_ms, has_change = await asyncio.to_thread(_capture_redacted)
                        # Change-gated streaming: skip sending duplicate frames on an idle screen until 4s heartbeat
                        if not first_frame and not forced and not has_change and (now - last_sent) < heartbeat:
                            await asyncio.sleep(0.06)
                            continue
                        out = clean_img.resize((self.video_width, self.video_height))
                        buf = io.BytesIO()
                        out.save(buf, format="JPEG", quality=75)
                        await session.send_realtime_input(
                            video=types.Blob(data=buf.getvalue(), mime_type="image/jpeg")
                        )
                        last_sent = time.monotonic()
                        first_frame = False
                    except Exception as exc:
                        self._log(f"LIVE VIDEO warn: {exc}")
                await asyncio.sleep(0.04)

        async def _audio_sender() -> None:
            import sounddevice as sd

            dev_idx, native_sr, dev_label = voice_engine.select_best_input_device()
            self._log(f"LIVE MIC open: {dev_label}")
            block_samples = max(320, int(round(native_sr * 0.032)))  # 32 ms chunks
            pcm_q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=96)
            loop = asyncio.get_running_loop()

            def _cb(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
                if not self._mic_enabled or self._stop_ev.is_set():
                    if self.on_level:
                        self.on_level(0.0)
                    return
                mono = indata[:, 0]
                rms = float(np.sqrt(np.mean(mono * mono)))
                # Acoustic echo guard for Bluetooth HFP/SCO headsets:
                # attenuate soft playback bleed while AI speaks, while still allowing clear human barge-in!
                if self._player.is_speaking_recently(tail_sec=0.4) and rms < 0.085:
                    if self.on_level:
                        self.on_level(0.0)
                    mono = np.zeros_like(mono)
                elif self.on_level:
                    lvl = min(1.0, float(np.log1p(rms * 48.0) / np.log1p(12.0)))
                    self.on_level(lvl)
                if native_sr != 16000:
                    mono = voice_engine._resample_to_16k(mono, native_sr)
                pcm16 = np.clip(mono * 32767.0, -32768, 32767).astype(np.int16).tobytes()
                try:
                    loop.call_soon_threadsafe(pcm_q.put_nowait, pcm16)
                except Exception:
                    pass

            with sd.InputStream(
                samplerate=native_sr,
                channels=1,
                dtype="float32",
                blocksize=block_samples,
                device=dev_idx,
                callback=_cb,
            ):
                while not self._stop_ev.is_set():
                    try:
                        chunk = await asyncio.wait_for(pcm_q.get(), timeout=0.15)
                        await session.send_realtime_input(
                            audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
                        )
                    except asyncio.TimeoutError:
                        continue

        async def _text_sender() -> None:
            while not self._stop_ev.is_set():
                try:
                    txt = self._text_q.get_nowait()
                    self._log(f"LIVE TEXT -> \"{txt}\"")
                    self._force_frame_ev.set()
                    await asyncio.sleep(0.06)
                    await session.send_realtime_input(text=txt)
                except queue.Empty:
                    await asyncio.sleep(0.05)

        def _make_gate() -> safety_gate.SafetyGate:
            eff_mode = "dry_run" if self.dry_run else self.operating_mode
            return safety_gate.SafetyGate(
                operating_mode=eff_mode,
                safety_level=self.safety_level,
                confirm_callback=self.on_confirm_risk,
            )

        def _fg_window_title() -> str:
            fg_hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
            fg_win = win32_core.get_window_info(fg_hwnd) if fg_hwnd else None
            return (fg_win or {}).get("title", "") or (fg_win or {}).get("process", "")

        def _exec_tool_sync(name: str, args: dict[str, Any]) -> dict[str, Any]:
            t0 = time.perf_counter()
            srect = screen_rect_ref[0]
            gate = _make_gate()
            if name == "list_windows":
                wins = [
                    {"title": w["title"][:60], "process": w["process"], "foreground": w["foreground"], "minimized": w["minimized"]}
                    for w in win32_core.list_windows(include_all=False)[:12]
                    if w.get("title") and "skydive turbo" not in w["title"].lower()
                ]
                return {"ok": True, "windows": wins}

            if name == "guide_point":
                gx = float(args.get("x", 500))
                gy = float(args.get("y", 500))
                shape = str(args.get("shape", "arrow")).lower()
                label = str(args.get("label", "")).strip()
                gw = int(args.get("w", 96))
                gh = int(args.get("h", 42))
                sx, sy = action_dsl.map_coords_to_screen(gx, gy, srect, "norm1000")
                if self.on_guide_fx:
                    self.on_guide_fx(sx, sy, shape, label, gw, gh)
                elif self.on_click_fx:
                    self.on_click_fx(sx, sy, label or "GUIDE", True)
                tot_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                telemetry.record_event(route="guide", action=f"guide:{shape}", ok=True, mode=gate.operating_mode, model=self.active_model, dispatch_ms=tot_ms, total_ms=tot_ms, note=label)
                return {"ok": True, "guided": True, "shape": shape, "x": sx, "y": sy, "label": label, "ms": tot_ms}

            if name == "wait_window":
                target = str(args.get("target", "")).strip()
                timeout_s = max(1.0, min(20.0, float(args.get("timeout_sec", 12.0))))
                deadline = time.monotonic() + timeout_s
                found_win = None
                while time.monotonic() < deadline and not self._stop_ev.is_set() and not state.is_stopped():
                    w = win32_core.find_window(target)
                    if w and not w.get("minimized") and w["rect"]["width"] > 100:
                        found_win = w
                        break
                    time.sleep(0.18)
                if found_win:
                    # Focus and wait for heavy GPU apps (Blender/Unreal/VS Code) to finish initial render
                    win32_core.focus_window(found_win["hwnd"])
                    proc_l = (found_win.get("process") or "").lower()
                    heavy_gpu = proc_l in ("blender.exe", "unrealeditor.exe", "unrealengine.exe", "code.exe", "photoshop.exe", "resolve.exe", "unity.exe")
                    settle = 1.35 if heavy_gpu else 0.45
                    time.sleep(settle)
                    return {
                        "ok": True,
                        "appeared": True,
                        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                        "window": found_win["title"],
                        "process": found_win["process"],
                        "settle_s": settle,
                    }
                return {"ok": False, "appeared": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1), "target": target}

            if name == "quit_self":
                if self.on_quit_self:
                    self.on_quit_self()
                return {"ok": True, "quitting": True}

            if name == "run_task":
                import json as _json

                goal_txt = str(args.get("goal", "")).strip()
                max_turns = max(2, min(24, int(args.get("max_steps", 14))))
                if not goal_txt:
                    return {"ok": False, "error": "missing_goal"}
                if self.planner is None or not self.planner.is_configured:
                    return {"ok": False, "error": "planner_not_configured (open Settings ⚙ to add a vision model)"}

                # In GUIDE mode, run visual guidance instead of acting!
                if gate.operating_mode == "guide":
                    clean_img, cur_rect, rmeta, cap_ms, _ = _capture_redacted()
                    img_b64, _ = dxgi_capture.encode_image_b64(clean_img, target_width=1280, target_height=720, jpeg_quality=84)
                    fg_title = _fg_window_title()
                    g_res = self.planner.guide_visual(goal=goal_txt, image_b64=img_b64, active_window=fg_title)
                    if g_res.get("found") and g_res.get("x") is not None and g_res.get("y") is not None:
                        sx, sy = action_dsl.map_coords_to_screen(float(g_res["x"]), float(g_res["y"]), cur_rect, "norm1000")
                        if self.on_guide_fx:
                            self.on_guide_fx(sx, sy, str(g_res.get("shape", "arrow")), str(g_res.get("label", "")), int(g_res.get("w", 96)), int(g_res.get("h", 42)))
                    tot_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    telemetry.record_event(route="guide", action=goal_txt[:32], ok=True, mode="guide", model=str(g_res.get("model", "")), capture_ms=cap_ms, redact_ms=rmeta["redact_ms"], infer_ms=float(g_res.get("wall_ms", 0)), total_ms=tot_ms)
                    return {"ok": True, "mode": "guide", **g_res, "ms": tot_ms}

                self._task_cancel.clear()
                state.clear_stopped()
                if self.on_set_agent_active:
                    self.on_set_agent_active(gate.operating_mode == "drive")

                history: list[str] = []
                last_sig = ""
                repeat_hits = 0
                completed = False
                aborted_reason = ""
                turns_run = 0
                try:
                    for turn in range(max_turns):
                        if self._task_cancel.is_set() or self._stop_ev.is_set() or state.is_stopped():
                            aborted_reason = "cancelled_by_user"
                            break
                        turns_run = turn + 1
                        self._emit_state("thinking", f"Adım {turns_run} · {goal_txt[:26]}")

                        t_turn = time.perf_counter()
                        clean_img, cur_rect, rmeta, cap_ms, _ = _capture_redacted()
                        img_b64, _ = dxgi_capture.encode_image_b64(
                            clean_img, target_width=1280, target_height=720, jpeg_quality=84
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
                        if fg_win and live_dom_uia.LiveUIACache.is_browser_process(fg_win.get("process", "")) and _is_cdp_ready_cached():
                            dom = cdp.extract_dom(title_hint=fg_title)
                            if dom and dom.get("count", 0) > 0:
                                dom_preview = dom.get("compact", "")

                        steps, meta = self.planner.act_visual(
                            goal=goal_txt,
                            image_b64=img_b64,
                            active_window=fg_title,
                            open_windows=vis_wins,
                            history=history,
                            dom_preview=dom_preview,
                        )
                        turn_ms = round((time.perf_counter() - t_turn) * 1000.0, 0)
                        if self.on_metrics:
                            self.on_metrics(f"T{turns_run} {turn_ms:.0f}ms")
                        self._log(f"RUN_TASK T{turns_run}/{max_turns} [{meta['model']}] ({turn_ms:.0f}ms) -> {meta['raw'][:240]}")

                        if not steps:
                            history.append(f"Turn {turns_run}: empty plan")
                            break

                        chunk_ops: list[action_dsl.ActionOp] = []
                        for s_obj in steps:
                            chunk_ops.extend(action_dsl.parse_actions(_json.dumps(s_obj, ensure_ascii=False), coord_mode="norm1000"))
                        if not chunk_ops:
                            break

                        cur_sig = "|".join(f"{o.op}:{o.args}" for o in chunk_ops if o.op != "DONE")
                        if cur_sig and cur_sig == last_sig:
                            repeat_hits += 1
                            if repeat_hits >= 2:
                                self._log(f"RUN_TASK anti-loop stopped: {cur_sig}")
                                aborted_reason = "stuck_repeating_same_step"
                                break
                            history.append(
                                f"WARNING: Turn {turns_run} repeated identical action ({cur_sig[:90]}). "
                                "Inspect screenshot carefully and try a DIFFERENT strategy!"
                            )
                        else:
                            last_sig = cur_sig
                            repeat_hits = 0

                        step_summaries: list[str] = []
                        for op in chunk_ops:
                            if self._task_cancel.is_set() or self._stop_ev.is_set() or state.is_stopped():
                                aborted_reason = "cancelled_by_user"
                                break
                            if op.op == "DONE":
                                completed = True
                                break
                            if op.op == "SAY":
                                say_txt = str(op.args.get("text", "")).strip()
                                if say_txt:
                                    step_summaries.append(f"SAY:{say_txt[:60]}")
                                continue
                            if op.op == "QUIT_SELF":
                                completed = True
                                if self.on_quit_self:
                                    self.on_quit_self()
                                break

                            self._emit_state("acting", f"Adım {turns_run} · {op.op}")
                            op_dec = gate.evaluate(op, active_window=fg_title)
                            if not op_dec.allowed:
                                step_summaries.append(f"{op.op} DENIED({op_dec.reason})")
                                aborted_reason = op_dec.reason
                                break
                            op_dry = self.dry_run or op_dec.decision == "dry_run"
                            if op.op in ("L", "R", "D", "MID", "MOVE"):
                                sx, sy = action_dsl.map_coords_to_screen(op.args["x"], op.args["y"], cur_rect, op.coord_mode)
                                if op.op != "MOVE" and self.on_is_inside_pill and self.on_is_inside_pill(sx, sy):
                                    step_summaries.append(f"{op.op} BLOCKED_PILL({sx},{sy})")
                                    continue
                                if self.on_notify_cursor:
                                    self.on_notify_cursor(sx, sy, 0.55)
                                if op.op != "MOVE" and self.on_click_fx:
                                    self.on_click_fx(sx, sy, f"T{turns_run} · {op.op}", op_dry)
                            elif op.op in ("DRAG", "DRAW"):
                                if self.on_notify_cursor:
                                    self.on_notify_cursor(cur_rect["width"] // 2, cur_rect["height"] // 2, 8.0)

                            if op.op == "W":
                                ms_w = min(3000, max(50, int(op.args.get("ms", 500))))
                                dl = time.perf_counter() + ms_w / 1000.0
                                while time.perf_counter() < dl and not self._task_cancel.is_set() and not state.is_stopped():
                                    time.sleep(0.04)
                                step_summaries.append(f"WAIT({ms_w}ms)")
                            else:
                                ex = executor.execute_chunk(ops=[op], screen_rect=cur_rect, dry_run=op_dry)
                                st_r = ex["steps"][0] if ex.get("steps") else ex
                                step_summaries.append(f"{op.op}->{st_r.get('via') or st_r.get('key') or st_r.get('app') or st_r.get('x', 'ok')}")
                                if op.op in ("DRAG", "DRAW"):
                                    pos_now = win32_core.get_cursor_pos()
                                    if pos_now and self.on_notify_cursor:
                                        self.on_notify_cursor(pos_now[0], pos_now[1], 0.45)

                        history.append(f"T{turns_run}: " + ", ".join(step_summaries[:6]))
                        if completed or aborted_reason or self.dry_run:
                            break
                        time.sleep(0.18)
                finally:
                    if self.on_set_agent_active:
                        self.on_set_agent_active(False)

                return {
                    "ok": completed and not aborted_reason,
                    "completed": completed,
                    "aborted": aborted_reason or None,
                    "turns": turns_run,
                    "history": history[-5:],
                    "ms": round((time.perf_counter() - t0) * 1000.0, 1),
                }

            if name == "smart_click":
                target = str(args.get("target", "")).strip()
                btn = str(args.get("button", "left")).lower()
                clicks = max(1, int(args.get("clicks", 1)))
                high_res = bool(args.get("high_res", False))
                if not target:
                    return {"ok": False, "error": "missing_target"}

                # Tier 1: Ultra-fast Win32 UIA / CDP match (~15-40 ms, 0.0 px error)
                # Skip slow UIA on visual-only apps AND on Chromium browsers when CDP isn't attached (saves 250-500ms!)
                fg_hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
                fg_win = win32_core.get_window_info(fg_hwnd) if fg_hwnd else None
                fg_proc = (fg_win or {}).get("process", "")
                is_browser = live_dom_uia.LiveUIACache.is_browser_process(fg_proc)
                cdp_ready = _is_cdp_ready_cached() if is_browser else False
                should_try_uia = (
                    fg_win is not None
                    and not live_dom_uia.LiveUIACache.is_visual_only_process(fg_proc)
                    and (not is_browser or cdp_ready)
                )
                if should_try_uia:
                    try:
                        snap = uia_cache.get_snapshot(cdp=(cdp if cdp_ready else None))
                        hit = _match_uia_element(snap.get("elements", []), target, is_inside_pill=self.on_is_inside_pill)
                        if hit is not None:
                            cx, cy = int(hit["center"][0]), int(hit["center"][1])
                            if self.on_notify_cursor:
                                self.on_notify_cursor(cx, cy, 0.45)
                            t_ms_so_far = round((time.perf_counter() - t0) * 1000.0, 0)
                            if self.on_click_fx:
                                self.on_click_fx(cx, cy, f"UIA · {t_ms_so_far:.0f}ms", self.dry_run)
                            if not self.dry_run:
                                if hit.get("source") == "cdp" and btn == "left" and clicks == 1 and cdp.click_id(int(hit["id"])):
                                    via = "cdp_direct"
                                else:
                                    fast_input.fast_click(cx, cy, button=btn, clicks=clicks)
                                    via = "uia_exact"
                                uia_cache.invalidate()
                            else:
                                via = "uia_dry"
                            return {
                                "ok": True,
                                "via": via,
                                "target": target,
                                "matched": hit.get("name"),
                                "x": cx,
                                "y": cy,
                                "ms": round((time.perf_counter() - t0) * 1000.0, 1),
                            }
                    except Exception as exc:
                        self._log(f"SNIPER UIA warn: {exc}")

                # Tier 2: Local RX 6700 XT Holo-3.1-0.8B visual sniper (~450 ms @ 1024x576 or ~650 ms @ 1280x720)
                if gate.operating_mode == "guide":
                    # In GUIDE mode, locate visually and draw Guide arrow/circle instead of clicking!
                    pass
                else:
                    s_dec = gate.evaluate(action_dsl.ActionOp("SMART_CLICK", {"target": target}), active_window=_fg_window_title())
                    if not s_dec.allowed:
                        return {"ok": False, "error": s_dec.decision, "reason": s_dec.reason, "target": target}

                clean_img, cur_rect, rmeta, cap_ms, _ = _capture_redacted()
                # Higher resolution (1280x720 default / 1600x900 high_res, q=88) for sharp grounding on small buttons
                sw, sh = (1600, 900) if high_res else (1280, 720)
                img_b64, _ = dxgi_capture.encode_image_b64(clean_img, target_width=sw, target_height=sh, jpeg_quality=88)

                nx_val: float | None = None
                ny_val: float | None = None
                sniper_via = ""
                sniper_ms = 0.0

                s_cli = _get_sniper_client()
                if s_cli is not None:
                    try:
                        inf = s_cli.complete(
                            system_prompt=_SNIPER_SYSTEM_PROMPT,
                            user_text=f"Find and click: {target}",
                            image_b64=img_b64,
                            max_tokens=32,
                            temperature=0.0,
                            enable_thinking=False,
                        )
                        sniper_ms = inf.wall_ms
                        raw_low = inf.text.lower()
                        if "not_found" in raw_low:
                            return {
                                "ok": False,
                                "found": False,
                                "via": "local_0.8b_sniper",
                                "target": target,
                                "sniper_ms": sniper_ms,
                                "ms": round((time.perf_counter() - t0) * 1000.0, 1),
                            }
                        parsed_ops = action_dsl.parse_actions(inf.text, coord_mode="norm1000")
                        if parsed_ops and "x" in parsed_ops[0].args and "y" in parsed_ops[0].args:
                            nx_val = float(parsed_ops[0].args["x"])
                            ny_val = float(parsed_ops[0].args["y"])
                            sniper_via = f"local_0.8b_{sw}"
                        else:
                            self._log(f"SNIPER 0.8B unparseable: {inf.text[:100]}")
                    except Exception as exc:
                        self._log(f"SNIPER 0.8B warn (falling back to cloud): {exc}")

                # Tier 3: Automatic BYOM Cloud fallback ONLY if local 0.8B isn't ready yet or errored
                if nx_val is None and self.planner is not None and self.planner.is_configured:
                    try:
                        loc = self.planner.locate_visual(target=target, image_b64=img_b64)
                        sniper_ms = float(loc.get("wall_ms", 0.0))
                        if not loc.get("found"):
                            return {
                                "ok": False,
                                "found": False,
                                "via": f"cloud_{loc.get('model', 'vision')}",
                                "target": target,
                                "sniper_ms": sniper_ms,
                                "ms": round((time.perf_counter() - t0) * 1000.0, 1),
                            }
                        nx_val = float(loc["x"])
                        ny_val = float(loc["y"])
                        sniper_via = f"cloud_{loc.get('model', 'vision')}"
                    except Exception as exc:
                        return {"ok": False, "error": f"sniper_failed: {exc}", "target": target}

                if nx_val is None or ny_val is None:
                    return {"ok": False, "error": "sniper_unavailable", "target": target}

                sx, sy = action_dsl.map_coords_to_screen(nx_val, ny_val, cur_rect, "norm1000")
                if gate.operating_mode == "guide":
                    if self.on_guide_fx:
                        self.on_guide_fx(sx, sy, "arrow", target[:30], 96, 42)
                    tot_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    telemetry.record_event(route="guide_sniper", action=target[:32], ok=True, mode="guide", model=sniper_via, capture_ms=cap_ms, redact_ms=rmeta["redact_ms"], infer_ms=sniper_ms, total_ms=tot_ms)
                    return {"ok": True, "guided": True, "via": sniper_via, "target": target, "x": sx, "y": sy, "sniper_ms": sniper_ms, "ms": tot_ms}

                if self.on_is_inside_pill and self.on_is_inside_pill(sx, sy):
                    return {"ok": False, "error": "blocked_self_click_on_pill", "via": sniper_via, "x": sx, "y": sy}
                if self.on_notify_cursor:
                    self.on_notify_cursor(sx, sy, 0.45)
                tag = "0.8B" if "0.8b" in sniper_via else "CLOUD"
                if self.on_click_fx:
                    self.on_click_fx(sx, sy, f"{tag} · {sniper_ms:.0f}ms", gate.operating_mode == "dry_run")
                t_disp = time.perf_counter()
                if gate.operating_mode == "drive":
                    fast_input.fast_click(sx, sy, button=btn, clicks=clicks)
                    uia_cache.invalidate()
                disp_ms = round((time.perf_counter() - t_disp) * 1000.0, 1)
                tot_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                telemetry.record_event(route=sniper_via, action=f"smart_click:{target[:20]}", ok=True, mode=gate.operating_mode, model=sniper_via, capture_ms=cap_ms, redact_ms=rmeta["redact_ms"], infer_ms=sniper_ms, dispatch_ms=disp_ms, total_ms=tot_ms)
                return {
                    "ok": True,
                    "via": sniper_via,
                    "target": target,
                    "x": sx,
                    "y": sy,
                    "norm_xy": [round(nx_val, 1), round(ny_val, 1)],
                    "sniper_ms": sniper_ms,
                    "ms": tot_ms,
                }

            if name == "ask_expert":
                task_q = str(args.get("task", "")).strip()
                if not task_q:
                    return {"ok": False, "error": "missing_task"}
                if self.planner is None or not self.planner.is_configured:
                    return {"ok": False, "error": "expert_not_configured (open Settings ⚙ to add a vision model)"}
                clean_img, cur_rect, _rmeta, _cap_ms, _ = _capture_redacted()
                img_b64, _ = dxgi_capture.encode_image_b64(clean_img, target_width=960, target_height=540, jpeg_quality=76)

                fg_title = _fg_window_title()
                vis_wins = [
                    f"{w['title'][:40]} ({w['process']})"
                    for w in win32_core.list_windows(include_all=False)[:8]
                    if w.get("title") and "skydive turbo" not in w["title"].lower()
                ]
                advice = self.planner.advise_visual(
                    task=task_q,
                    image_b64=img_b64,
                    active_window=fg_title,
                    open_windows=vis_wins,
                )
                self._log(f"EXPERT [{advice.get('model')}] ({advice.get('wall_ms')}ms): {advice.get('diagnosis')} | steps={advice.get('steps')}")
                return {
                    "ok": True,
                    "diagnosis": advice.get("diagnosis", ""),
                    "steps": advice.get("steps", []),
                    "warnings": advice.get("warnings", ""),
                    "expert_model": advice.get("model", ""),
                    "ms": round((time.perf_counter() - t0) * 1000.0, 1),
                }

            # Map Gemini tool calls onto our unified ActionOp executor
            mapping: dict[str, Any] = {}
            if name == "click":
                btn = str(args.get("button", "left")).lower()
                clicks = int(args.get("clicks", 1))
                act = "double_click" if clicks >= 2 else ("right_click" if btn == "right" else "click")
                mapping = {"action": act, "x": args.get("x", 500), "y": args.get("y", 500), "button": btn}
            elif name == "move_mouse":
                mapping = {"action": "move", "x": args.get("x", 500), "y": args.get("y", 500)}
            elif name == "drag":
                mapping = {"action": "drag", **args}
            elif name == "draw_strokes":
                mapping = {"action": "draw_strokes", "strokes": args.get("strokes", [])}
            elif name == "type_text":
                mapping = {"action": "type", "text": str(args.get("text", "")), "enter": bool(args.get("enter", False))}
            elif name == "press_key":
                mapping = {"action": "press", "key": str(args.get("key", "enter")), "count": int(args.get("count", 1))}
            elif name == "hotkey":
                mapping = {"action": "hotkey", "keys": args.get("keys", [])}
            elif name == "scroll":
                mapping = {"action": "scroll", "amount": int(args.get("amount", -300))}
            elif name == "open_app":
                mapping = {"action": "open_app", "name": str(args.get("name", ""))}
            elif name == "open_url":
                mapping = {"action": "open_url", "url": str(args.get("url", ""))}
            elif name == "focus_window":
                mapping = {"action": "focus_window", "target": str(args.get("target", ""))}
            elif name == "minimize_window":
                mapping = {"action": "minimize_window", "target": str(args.get("target", ""))}
            elif name == "maximize_window":
                mapping = {"action": "maximize_window", "target": str(args.get("target", ""))}
            elif name == "close_window":
                mapping = {"action": "close_window", "target": str(args.get("target", "")), "force": bool(args.get("force", False))}
            elif name == "hold_key":
                mapping = {"action": "hold", "key": str(args.get("key", "w")), "ms": int(args.get("ms", 300))}
            elif name == "relative_move":
                mapping = {"action": "relative_move", "dx": int(args.get("dx", 0)), "dy": int(args.get("dy", 0)), "steps": int(args.get("steps", 4))}
            else:
                return {"ok": False, "error": f"Unknown tool: {name}"}

            import json as _json

            ops = action_dsl.parse_actions(_json.dumps(mapping, ensure_ascii=False), coord_mode="norm1000")
            if not ops:
                return {"ok": False, "error": f"Invalid tool args: {args}"}
            op = ops[0]

            # 4-Tier SafetyGate check (respects DRIVE / GUIDE / DRY-RUN & SAFE / AUTO / TURBO confirmation)
            t_safe = time.perf_counter()
            decision = gate.evaluate(op, active_window=_fg_window_title())
            safe_ms = round((time.perf_counter() - t_safe) * 1000.0, 1)
            if not decision.allowed:
                hint = "Use guide_point(x, y, shape='arrow', label='...') to point without clicking." if decision.decision == "block_guide" else ""
                telemetry.record_event(route="gemini_live", action=name, ok=False, mode=gate.operating_mode, model=self.active_model, safety_ms=safe_ms, total_ms=round((time.perf_counter() - t0) * 1000.0, 1), note=decision.reason)
                return {"ok": False, "error": decision.decision, "reason": decision.reason, "hint": hint}
            effective_dry = self.dry_run or decision.decision == "dry_run"

            # Self-click pill guard & Skydive visual overlay rings
            if op.op in ("L", "R", "D", "MID"):
                sx, sy = action_dsl.map_coords_to_screen(op.args["x"], op.args["y"], srect, op.coord_mode)
                if self.on_is_inside_pill and self.on_is_inside_pill(sx, sy):
                    return {"ok": False, "error": "blocked_self_click_on_pill"}
                if self.on_notify_cursor:
                    self.on_notify_cursor(sx, sy, 0.45)
                if self.on_click_fx:
                    self.on_click_fx(sx, sy, f"LIVE · {op.op}", effective_dry)
            elif op.op == "MOVE":
                sx, sy = action_dsl.map_coords_to_screen(op.args["x"], op.args["y"], srect, op.coord_mode)
                if self.on_notify_cursor:
                    self.on_notify_cursor(sx, sy, 0.45)
            elif op.op in ("DRAG", "DRAW"):
                if self.on_notify_cursor:
                    self.on_notify_cursor(srect["width"] // 2, srect["height"] // 2, 8.0)

            t_disp = time.perf_counter()
            res = executor.execute_chunk(ops=[op], screen_rect=srect, dry_run=effective_dry)
            disp_ms = round((time.perf_counter() - t_disp) * 1000.0, 1)
            tot_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            step_out = res["steps"][0] if res.get("steps") else res
            telemetry.record_event(route="gemini_live", action=name, ok=True, mode=gate.operating_mode, model=self.active_model, safety_ms=safe_ms, dispatch_ms=disp_ms, total_ms=tot_ms)
            return {"ok": True, "ms": tot_ms, **step_out}

        tool_lock = asyncio.Lock()
        tool_tasks: set[asyncio.Task[Any]] = set()

        async def _handle_tool_batch(calls: list[Any]) -> None:
            async with tool_lock:
                if self._stop_ev.is_set():
                    return
                fn_responses = []
                for call in calls:
                    c_name = call.name
                    c_args = dict(call.args or {})
                    self._emit_state("acting", f"⚡ {c_name}")
                    safe_args = dict(c_args)
                    if c_name == "type_text" and "text" in safe_args:
                        safe_args["text"] = privacy_guard.redact_typed_for_log(str(safe_args["text"]), _fg_window_title())
                    self._log(f"LIVE TOOL CALL: {c_name}({safe_args})")
                    t_tool = time.perf_counter()
                    try:
                        result = await asyncio.to_thread(_exec_tool_sync, c_name, c_args)
                    except Exception as exc:
                        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                    t_ms = round((time.perf_counter() - t_tool) * 1000.0, 1)
                    self._log(f"LIVE TOOL DONE: {c_name} ({t_ms}ms) -> {result}")
                    if self.on_metrics:
                        self.on_metrics(f"{c_name} {t_ms:.0f}ms")
                    fn_responses.append(
                        types.FunctionResponse(name=c_name, id=call.id, response={"result": result})
                    )

                if self._stop_ev.is_set():
                    return
                # Give UI animation ~160 ms to settle before grabbing fresh post-action frame (skip delay for read-only calls!)
                mutated = any(c.name not in ("list_windows", "ask_expert") for c in calls)
                if mutated:
                    await asyncio.sleep(0.16)
                    self._force_frame_ev.set()
                    await asyncio.sleep(0.05)
                try:
                    await session.send_tool_response(function_responses=fn_responses)
                except Exception as exc:
                    self._log(f"LIVE TOOL RESPONSE warn: {exc}")

        async def _receiver() -> None:
            while not self._stop_ev.is_set():
                async for resp in session.receive():
                    if self._stop_ev.is_set():
                        break

                    # 0. Capture session resumption handle for seamless reconnects across long sessions
                    sru = getattr(resp, "session_resumption_update", None)
                    if sru is not None and getattr(sru, "new_handle", None):
                        self._resume_handle = str(sru.new_handle)

                    # 1. Server content: barge-in interruption, transcripts, live voice audio
                    sc = getattr(resp, "server_content", None)
                    if sc is not None:
                        if getattr(sc, "interrupted", False):
                            self._player.flush()
                            self._log("LIVE BARGE-IN (user interrupted)")
                            self._emit_state("listening", "Dinliyorum…")

                        in_tr = getattr(sc, "input_transcription", None)
                        if in_tr and getattr(in_tr, "text", None):
                            txt = in_tr.text.strip()
                            if txt:
                                self._log(f"LIVE USER: {txt}")
                                low_u = txt.lower().strip(".!?, ")
                                if low_u in ("dur", "iptal", "stop", "cancel", "bırak", "dur dur", "yeter"):
                                    self.cancel_active_task()
                                self._emit_state("thinking", f"“{txt}”")

                        out_tr = getattr(sc, "output_transcription", None)
                        if out_tr and getattr(out_tr, "text", None):
                            txt = out_tr.text.strip()
                            if txt:
                                self._log(f"LIVE AI: {txt}")
                                self._emit_state("acting", txt)

                        mt = getattr(sc, "model_turn", None)
                        if mt and getattr(mt, "parts", None):
                            for part in mt.parts:
                                idata = getattr(part, "inline_data", None)
                                if idata and getattr(idata, "data", None):
                                    self._player.push(idata.data)
                                ptxt = getattr(part, "text", None)
                                if ptxt and ptxt.strip():
                                    self._log(f"LIVE TEXT_REPLY: {ptxt.strip()}")

                        if getattr(sc, "turn_complete", False):
                            self._emit_state("listening" if self._mic_enabled else "idle", "Canlı · Konuş!")

                    # 2. Live Tool Calls — dispatched asynchronously so session.receive() NEVER blocks WebSocket keepalive pings!
                    tc = getattr(resp, "tool_call", None)
                    if tc and getattr(tc, "function_calls", None):
                        t_bg = asyncio.create_task(_handle_tool_batch(list(tc.function_calls)))
                        tool_tasks.add(t_bg)
                        t_bg.add_done_callback(tool_tasks.discard)

        tasks = [
            asyncio.create_task(_video_sender()),
            asyncio.create_task(_audio_sender()),
            asyncio.create_task(_text_sender()),
            asyncio.create_task(_receiver()),
        ]
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for t in done:
                exc = t.exception()
                if exc and not self._stop_ev.is_set():
                    raise exc
        finally:
            self._task_cancel.set()
            for t in list(tasks) + list(tool_tasks):
                t.cancel()
            await asyncio.gather(*list(tasks), *list(tool_tasks), return_exceptions=True)
            if sniper_client_ref[0] is not None:
                try:
                    sniper_client_ref[0].close()
                except Exception:
                    pass
            cdp.close()
            executor.close()
            stream.close()
