"""Low-latency local TR+EN voice capture (WASAPI-first, BT SCO friendly) + faster-whisper STT."""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
import queue
import threading
import time
from typing import Any, Callable

import numpy as np

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


@dataclass
class TranscriptResult:
    text: str
    stt_ms: float
    audio_sec: float
    language: str = "auto"
    error: str | None = None


def select_best_input_device(explicit_index: int | None = None) -> tuple[int | None, int, str]:
    """
    Pick the cleanest low-latency input device:
    Strongly prefer Windows WASAPI matching the default input mic (avoids MME 44.1->16kHz Bluetooth distortion).
    Returns (device_index, native_samplerate, label).
    """
    try:
        import sounddevice as sd
    except Exception:
        return explicit_index, 16000, "unavailable"

    devices = sd.query_devices()
    if explicit_index is not None and 0 <= explicit_index < len(devices):
        d = devices[explicit_index]
        ha = sd.query_hostapis(d["hostapi"])["name"]
        return explicit_index, int(round(d["default_samplerate"])), f"[{explicit_index}] {d['name']} ({ha})"

    try:
        def_in = sd.default.device[0]
    except Exception:
        def_in = sd.default.device
    def_name = ""
    if def_in is not None and 0 <= int(def_in) < len(devices):
        def_name = str(devices[int(def_in)]["name"]).strip()

    # 1. Exact/prefix match of default mic on Windows WASAPI (e.g. Bluetooth headset WASAPI 16000 Hz)
    base_token = def_name.split("(")[-1].rstrip(")").strip().lower() if "(" in def_name else def_name.lower()
    wasapi_candidates: list[tuple[int, dict[str, Any]]] = []
    for idx, d in enumerate(devices):
        if d["max_input_channels"] <= 0:
            continue
        ha = sd.query_hostapis(d["hostapi"])["name"]
        if "wasapi" not in ha.lower():
            continue
        name_l = str(d["name"]).lower()
        if "cable output" in name_l or "stereo mix" in name_l:
            continue
        wasapi_candidates.append((idx, d))
        if base_token and base_token in name_l:
            return idx, int(round(d["default_samplerate"])), f"[{idx}] {d['name']} (WASAPI {int(d['default_samplerate'])}Hz)"

    # 2. Any real physical WASAPI mic (skip VB-Cable)
    if wasapi_candidates:
        idx, d = wasapi_candidates[0]
        return idx, int(round(d["default_samplerate"])), f"[{idx}] {d['name']} (WASAPI {int(d['default_samplerate'])}Hz)"

    # 3. Fallback to system default input
    if def_in is not None and 0 <= int(def_in) < len(devices):
        d = devices[int(def_in)]
        ha = sd.query_hostapis(d["hostapi"])["name"]
        return int(def_in), int(round(d["default_samplerate"])), f"[{int(def_in)}] {d['name']} ({ha} {int(d['default_samplerate'])}Hz)"

    return None, 16000, "default"


def _resample_to_16k(audio: np.ndarray, src_sr: int) -> np.ndarray:
    """Fast clean linear/polyphase resampling to 16 kHz float32 for Whisper."""
    if src_sr == 16000 or len(audio) == 0:
        return audio.astype(np.float32, copy=False)
    dst_len = max(1, int(round(len(audio) * 16000.0 / float(src_sr))))
    x_old = np.linspace(0.0, 1.0, len(audio), endpoint=False)
    x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)


class LocalVoiceEngine:
    """
    Captures mono audio via Windows WASAPI at native sample rate (BT-SCO-Guard friendly:
    opens mic only during listening, waits ~280 ms for BT eSCO link settle so first syllable never clips)
    and transcribes locally via faster-whisper INT8 with automatic Turkish + English detection.
    """

    TARGET_SR = 16000

    def __init__(
        self,
        whisper_model: str = "base",
        language: str | None = None,  # None = auto TR+EN; set "tr" or "en" for ~450 ms turbo STT!
        compute_type: str = "int8",
        silence_threshold: float = 0.012,
        silence_end_sec: float = 0.55,
        max_utterance_sec: float = 16.0,
        bt_settle_sec: float = 0.26,
        device_index: int | None = None,
    ) -> None:
        self.whisper_model_name = whisper_model
        self.language = language
        self.compute_type = compute_type
        self.silence_threshold = silence_threshold
        self.silence_end_sec = silence_end_sec
        self.max_utterance_sec = max_utterance_sec
        self.bt_settle_sec = bt_settle_sec
        self.explicit_device_index = device_index

        self.active_device_label = ""
        self._model: Any = None
        self._model_lock = threading.Lock()
        self._model_ready = threading.Event()
        self._model_error: str | None = None

        self._recording = False
        self._hands_free = False
        self._stop_event = threading.Event()
        self._rec_thread: threading.Thread | None = None

        # Callbacks set by UI
        self.on_level: Callable[[float], None] | None = None
        self.on_state: Callable[[str], None] | None = None
        self.on_transcript: Callable[[TranscriptResult], None] | None = None
        self.on_log: Callable[[str], None] | None = None

    def _log(self, msg: str) -> None:
        if self.on_log is not None:
            try:
                self.on_log(msg)
            except Exception:
                pass

    def preload_async(self) -> None:
        """Load faster-whisper model on a background thread so UI launches instantaneously."""
        threading.Thread(target=self._ensure_model, daemon=True).start()

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model
            t0 = time.perf_counter()
            self._log(f"STT loading faster-whisper '{self.whisper_model_name}' (INT8, auto TR/EN)...")
            try:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(
                    self.whisper_model_name,
                    device="cpu",
                    compute_type=self.compute_type,
                    cpu_threads=6,
                )
                self._model_error = None
                self._log(f"STT READY ({self.whisper_model_name}) in {(time.perf_counter() - t0):.1f}s")
            except Exception as exc:
                self._model_error = f"{type(exc).__name__}: {exc}"
                self._model = None
                self._log(f"STT ERROR: {self._model_error}")
            finally:
                self._model_ready.set()
            return self._model

    @property
    def is_recording(self) -> bool:
        return self._recording

    @property
    def is_hands_free(self) -> bool:
        return self._hands_free

    @property
    def model_error(self) -> str | None:
        return self._model_error

    def start_utterance(self, auto_endpoint: bool = True) -> bool:
        if self._recording:
            return False
        self._stop_event.clear()
        self._recording = True
        self._rec_thread = threading.Thread(
            target=self._capture_loop,
            kwargs={"auto_endpoint": auto_endpoint, "continuous": False},
            daemon=True,
        )
        self._rec_thread.start()
        return True

    def stop_utterance(self) -> None:
        self._stop_event.set()

    def set_hands_free(self, enabled: bool) -> None:
        if enabled == self._hands_free:
            return
        self._hands_free = enabled
        if enabled:
            self._stop_event.clear()
            if not self._recording:
                self._recording = True
                self._rec_thread = threading.Thread(
                    target=self._capture_loop,
                    kwargs={"auto_endpoint": True, "continuous": True},
                    daemon=True,
                )
                self._rec_thread.start()
        else:
            self._stop_event.set()

    def _emit_level(self, lvl: float) -> None:
        if self.on_level is not None:
            try:
                self.on_level(lvl)
            except Exception:
                pass

    def _emit_state(self, st: str) -> None:
        if self.on_state is not None:
            try:
                self.on_state(st)
            except Exception:
                pass

    def _emit_transcript(self, res: TranscriptResult) -> None:
        if self.on_transcript is not None:
            try:
                self.on_transcript(res)
            except Exception:
                pass

    def _capture_loop(self, auto_endpoint: bool, continuous: bool) -> None:
        try:
            import sounddevice as sd
        except Exception as exc:
            self._recording = False
            self._emit_transcript(TranscriptResult("", 0.0, 0.0, error=f"sounddevice unavailable: {exc}"))
            return

        dev_idx, native_sr, dev_label = select_best_input_device(self.explicit_device_index)
        self.active_device_label = dev_label
        self._log(f"MIC open: {dev_label}")
        block_samples = max(256, int(round(native_sr * 0.02)))  # 20 ms chunks
        audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=320)

        def _cb(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            try:
                audio_q.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass

        try:
            with sd.InputStream(
                samplerate=native_sr,
                channels=1,
                dtype="float32",
                blocksize=block_samples,
                device=dev_idx,
                callback=_cb,
            ):
                # Wait briefly for Bluetooth eSCO / WASAPI audio endpoint to stabilize (prevents clipping first word)
                settle_end = time.monotonic() + self.bt_settle_sec
                while time.monotonic() < settle_end and not self._stop_event.is_set():
                    try:
                        audio_q.get(timeout=0.05)
                    except queue.Empty:
                        pass

                while True:
                    self._emit_state("listening")
                    chunks: list[np.ndarray] = []
                    speech_started = False
                    speech_start_t = 0.0
                    last_voice_t = time.monotonic()
                    start_t = time.monotonic()
                    noise_floor = self.silence_threshold
                    smooth_lvl = 0.0

                    while not self._stop_event.is_set():
                        try:
                            blk = audio_q.get(timeout=0.06)
                        except queue.Empty:
                            continue

                        rms = float(np.sqrt(np.mean(blk * blk)))
                        norm = min(1.0, math.log1p(rms * 46.0) / math.log1p(12.0))
                        smooth_lvl = smooth_lvl * 0.55 + norm * 0.45
                        self._emit_level(smooth_lvl)

                        now = time.monotonic()
                        if not speech_started:
                            if now - start_t < 0.30:
                                noise_floor = max(self.silence_threshold, min(0.05, noise_floor * 0.85 + rms * 1.8 * 0.15))
                            # Keep ~320 ms pre-roll so initial consonants are always intact
                            chunks.append(blk)
                            if len(chunks) > 16:
                                chunks.pop(0)
                            if rms > max(self.silence_threshold, noise_floor * 1.45):
                                speech_started = True
                                speech_start_t = now
                                last_voice_t = now
                            elif not continuous and (now - start_t) > 7.5:
                                break
                        else:
                            chunks.append(blk)
                            if rms > max(self.silence_threshold * 0.72, noise_floor * 1.15):
                                last_voice_t = now
                            if auto_endpoint and (now - last_voice_t) >= self.silence_end_sec and (now - speech_start_t) >= 0.35:
                                break
                            if (now - speech_start_t) >= self.max_utterance_sec:
                                break

                    self._emit_level(0.0)
                    if speech_started and len(chunks) >= 8:
                        raw_audio = np.concatenate(chunks)
                        audio_16k = _resample_to_16k(raw_audio, native_sr)
                        # Normalize quiet Bluetooth mics cleanly without clipping
                        peak = float(np.max(np.abs(audio_16k)))
                        if 0.005 < peak < 0.35:
                            audio_16k = np.clip(audio_16k * (0.65 / peak), -1.0, 1.0)

                        if not continuous:
                            self._recording = False
                            res = self.transcribe_audio(audio_16k)
                            self._emit_transcript(res)
                            return
                        else:
                            res = self.transcribe_audio(audio_16k)
                            if res.text:
                                self._emit_transcript(res)
                    else:
                        if not continuous:
                            self._emit_state("idle")
                            return

                    if self._stop_event.is_set() or not self._hands_free:
                        return
        except Exception as exc:
            self._emit_transcript(TranscriptResult("", 0.0, 0.0, error=f"Mic error: {exc}"))
        finally:
            self._recording = False
            self._emit_level(0.0)

    def transcribe_audio(self, audio: np.ndarray) -> TranscriptResult:
        """Run faster-whisper INT8 transcription on 16 kHz float32 audio array (auto TR+EN)."""
        dur = round(len(audio) / float(self.TARGET_SR), 2)
        self._emit_state("transcribing")
        model = self._ensure_model()
        if model is None:
            return TranscriptResult("", 0.0, dur, error=self._model_error or "Whisper model unavailable")

        t0 = time.perf_counter()
        try:
            segments, info = model.transcribe(
                audio,
                language=self.language,
                beam_size=1,
                best_of=1,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 280},
                condition_on_previous_text=False,
                initial_prompt=(
                    "Steam, Chrome, YouTube Music, Spotify, Discord, Unreal Engine, Blender, Minecraft, VS Code, "
                    "draw a plane, close Steam, open Chrome, play music, kapat, aç, tıkla, çiz, yaz, ara."
                ),
            )
            text = " ".join(s.text.strip() for s in segments if s.text and s.text.strip()).strip()
            stt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            lang = getattr(info, "language", self.language or "auto")
            return TranscriptResult(text=text, stt_ms=stt_ms, audio_sec=dur, language=lang)
        except Exception as exc:
            return TranscriptResult("", round((time.perf_counter() - t0) * 1000.0, 1), dur, error=str(exc))

    def close(self) -> None:
        self._hands_free = False
        self._stop_event.set()
