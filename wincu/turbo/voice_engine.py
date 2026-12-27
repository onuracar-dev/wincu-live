"""Low-latency 100% local TR+EN voice capture (WASAPI-first, BT SCO friendly) + RX/Vulkan whisper-server large-v3-turbo (with CPU faster-whisper & opt-in Gemini STT)."""

from __future__ import annotations

from dataclasses import dataclass
import io
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
from typing import Any, Callable
import wave

import httpx
import numpy as np

from . import secret_store

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

ROOT = Path(__file__).resolve().parent.parent.parent
WHISPER_VULKAN_EXE = ROOT / "runtime" / "whisper-vulkan" / "whisper-server.exe"
WHISPER_MODEL_CANDIDATES = (
    ROOT / "models" / "whisper" / "ggml-large-v3-turbo-q8_0.bin",
    ROOT / "models" / "whisper" / "ggml-large-v3-turbo.bin",
    ROOT / "models" / "whisper" / "ggml-large-v3-turbo-q5_0.bin",
    ROOT / "models" / "whisper" / "ggml-large-v3-q5_0.bin",
    ROOT / "models" / "whisper" / "ggml-medium-q5_0.bin",
)

_HALLUCINATION_RE = re.compile(
    r"^\s*(?:(?:[çc]eviri\s+ve\s+)?altyaz[ıi].{0,32}|izledi[ğg]iniz\s+i[çc]in\s+te[şs]ekk[üu]r.*|"
    r"abone\s+olmay[ıi]\s+unutmay[ıi]n.*|be[ğg]enmeyi\s+unutmay[ıi]n.*|"
    r"thank\s+you\s+for\s+watching.*|thanks\s+for\s+watching.*|subtitles\s+by.*|"
    r"(?:puh|ouch|hmm+|uh+|ah+|oh+|eh+|ha+)[\.\,\!\?\-\s]*|\[.*?\]|\(.*?\)|♪+|[\.\,\!\?\-\s]+)\s*$",
    re.IGNORECASE,
)


def _clean_transcript_text(raw: str) -> str:
    txt = re.sub(r"\s+", " ", (raw or "").replace("\r", " ").replace("\n", " ")).strip()
    low = txt.lower()
    if not txt or _HALLUCINATION_RE.match(txt) or "altyazı m.k" in low or "altyazi m.k" in low or "çeviri ve altyazı" in low:
        return ""
    return txt


def find_local_vulkan_whisper() -> tuple[Path | None, Path | None]:
    """Return (whisper_server_exe, ggml_model_path) if 100% local Vulkan Whisper GPU STT is installed."""
    if not WHISPER_VULKAN_EXE.exists():
        return None, None
    for cand in WHISPER_MODEL_CANDIDATES:
        if cand.exists():
            return WHISPER_VULKAN_EXE, cand
    return WHISPER_VULKAN_EXE, None


class _VulkanWhisperServer:
    """Persistent local RX 6700 XT / Vulkan whisper-server.exe manager (~880 ms large-v3-turbo, 0 API keys)."""

    def __init__(self, exe: Path, model: Path, port: int = 8082, log_fn: Callable[[str], None] | None = None) -> None:
        self.exe = exe
        self.model = model
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self._log = log_fn or (lambda _m: None)
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_fh: Any = None
        self._lock = threading.Lock()
        self._client = httpx.Client(timeout=25.0)
        self.ready = False

    def ensure_started(self, wait_timeout: float = 35.0) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self.ready:
                return True
            # Reuse an already-running local whisper-server on this port if healthy
            try:
                if self._client.get(f"{self.url}/", timeout=0.4).status_code in (200, 404):
                    self.ready = True
                    return True
            except Exception:
                pass

            self.stop_unlocked()
            log_path = ROOT / ".cu_state" / "whisper_vulkan.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_fh = open(log_path, "wb")
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            cmd = [
                str(self.exe),
                "-m",
                str(self.model),
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "-t",
                "6",
                "-bs",
                "3",
                "-bo",
                "2",
                "-nf",
                "-nt",
                "-sns",
                "-l",
                "tr",
            ]
            t0 = time.perf_counter()
            self._log(f"STT starting 100% LOCAL Vulkan GPU ({self.model.name}) on :{self.port} ...")
            self._proc = subprocess.Popen(cmd, stdout=self._log_fh, stderr=subprocess.STDOUT, creationflags=flags)

            deadline = time.monotonic() + wait_timeout
            while time.monotonic() < deadline:
                if self._proc.poll() is not None:
                    self._log(f"STT Vulkan server exited early (rc={self._proc.returncode})")
                    self.stop_unlocked()
                    return False
                try:
                    if self._client.get(f"{self.url}/", timeout=0.4).status_code in (200, 404):
                        self.ready = True
                        break
                except Exception:
                    pass
                time.sleep(0.2)

            if not self.ready:
                self._log("STT Vulkan server startup timed out.")
                self.stop_unlocked()
                return False

            # Pre-compile Vulkan shaders once with a tiny 0.25s silent clip so the user's 1st utterance is fast!
            try:
                wb = _float32_to_wav_bytes(np.zeros(4000, dtype=np.float32), 16000)
                self._client.post(
                    f"{self.url}/inference",
                    data={"language": "tr", "temperature": "0.0", "response_format": "json"},
                    files={"file": ("warm.wav", wb, "audio/wav")},
                    timeout=20.0,
                )
            except Exception:
                pass
            self._log(f"STT READY: 100% LOCAL Vulkan {self.model.name} on :{self.port} ({(time.perf_counter() - t0):.1f}s)")
            return True

    def transcribe(self, audio: np.ndarray, language: str | None) -> tuple[str, float]:
        t0 = time.perf_counter()
        wb = _float32_to_wav_bytes(audio, 16000)
        lang_arg = language if language in ("tr", "en") else "auto"
        resp = self._client.post(
            f"{self.url}/inference",
            data={
                "language": lang_arg,
                "temperature": "0.0",
                "response_format": "json",
                "prompt": "Chrome, YouTube Music, Blender, Spotify, Discord, VS Code.",
            },
            files={"file": ("cmd.wav", wb, "audio/wav")},
            timeout=25.0,
        )
        resp.raise_for_status()
        data = resp.json()
        txt = _clean_transcript_text(str(data.get("text", "")))
        return txt, round((time.perf_counter() - t0) * 1000.0, 1)

    def stop_unlocked(self) -> None:
        self.ready = False
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None

    def close(self) -> None:
        with self._lock:
            self.stop_unlocked()
        try:
            self._client.close()
        except Exception:
            pass


@dataclass
class TranscriptResult:
    text: str
    stt_ms: float
    audio_sec: float
    language: str = "auto"
    backend: str = "local"
    error: str | None = None


def _float32_to_wav_bytes(audio: np.ndarray, sample_rate: int = 16000) -> bytes:
    """Encode 16 kHz mono float32 audio array directly into compact in-memory PCM16 WAV bytes."""
    pcm16 = np.clip(audio * 32767.0, -32768.0, 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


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
        whisper_model: str = "auto",  # "auto" = 100% local Vulkan GPU large-v3-turbo (if installed) else local faster-whisper "turbo"; "gemini" = opt-in cloud
        language: str | None = "tr",  # "tr" | "en" | None (auto TR+EN)
        compute_type: str = "int8",
        silence_threshold: float = 0.018,
        silence_end_sec: float = 0.72,
        max_utterance_sec: float = 16.0,
        bt_settle_sec: float = 0.26,
        device_index: int | None = None,
        vulkan_port: int = 8082,
    ) -> None:
        self.stt_mode = (whisper_model or "auto").strip().lower()
        self.whisper_model_name = "turbo" if self.stt_mode in ("auto", "vulkan", "gemini", "local") else self.stt_mode
        self.language = language
        self.compute_type = compute_type
        self.silence_threshold = silence_threshold
        self.silence_end_sec = silence_end_sec
        self.max_utterance_sec = max_utterance_sec
        self.bt_settle_sec = bt_settle_sec
        self.explicit_device_index = device_index
        self.vulkan_port = vulkan_port

        self.active_device_label = ""
        self._model: Any = None
        self._model_lock = threading.Lock()
        self._model_ready = threading.Event()
        self._model_error: str | None = None
        self._vulkan_srv: _VulkanWhisperServer | None = None
        self._gemini_client: Any = None
        self._gemini_key_cached: str = ""
        self._gemini_stt_model = "gemini-2.5-flash"

        self._recording = False
        self._hands_free = False
        self._stop_event = threading.Event()
        self._rec_thread: threading.Thread | None = None

        # Callbacks set by UI
        self.on_level: Callable[[float], None] | None = None
        self.on_state: Callable[[str], None] | None = None
        self.on_transcript: Callable[[TranscriptResult], None] | None = None
        self.on_log: Callable[[str], None] | None = None

    def _use_vulkan_stt(self) -> bool:
        if self.stt_mode in ("gemini", "tiny", "base", "small", "medium", "turbo", "large-v3-turbo"):
            return False
        exe, mdl = find_local_vulkan_whisper()
        return exe is not None and mdl is not None

    def _use_gemini_stt(self) -> bool:
        # Opt-in ONLY (--stt gemini) — default is 100% local GPU Vulkan / CPU!
        return self.stt_mode == "gemini" and bool(secret_store.get_secret("gemini"))

    def _get_vulkan_server(self) -> _VulkanWhisperServer | None:
        exe, mdl = find_local_vulkan_whisper()
        if exe is None or mdl is None:
            return None
        if self._vulkan_srv is None:
            self._vulkan_srv = _VulkanWhisperServer(exe, mdl, port=self.vulkan_port, log_fn=self._log)
        return self._vulkan_srv

    def reload_backend(self) -> None:
        """Reset cached Gemini client after API key changes in Settings."""
        self._gemini_client = None
        self._gemini_key_cached = ""

    def _get_gemini_client(self) -> Any:
        key = secret_store.get_secret("gemini")
        if not key:
            return None
        if self._gemini_client is not None and self._gemini_key_cached == key:
            return self._gemini_client
        from google import genai

        self._gemini_client = genai.Client(api_key=key)
        self._gemini_key_cached = key
        return self._gemini_client

    def _log(self, msg: str) -> None:
        if self.on_log is not None:
            try:
                self.on_log(msg)
            except Exception:
                pass

    def preload_async(self) -> None:
        """Warm 100% local Vulkan GPU whisper-server (default), opt-in Gemini STT, or local faster-whisper."""
        if self._use_vulkan_stt():
            srv = self._get_vulkan_server()
            if srv is not None:
                threading.Thread(target=srv.ensure_started, daemon=True).start()
            return
        if self._use_gemini_stt():
            self._log(f"STT READY: Cloud {self._gemini_stt_model} (opt-in --stt gemini)")
            return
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

    def _transcribe_gemini(self, audio: np.ndarray, dur: float) -> TranscriptResult | None:
        """Ultra-accurate ~650 ms TR+EN speech transcription via gemini-2.5-flash (thinking_budget=0)."""
        # Instant 0 ms acoustic energy gate — never send pure silence to the API!
        rms = float(np.sqrt(np.mean(audio * audio))) if len(audio) else 0.0
        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if rms < 0.008 or peak < 0.025:
            return TranscriptResult(text="", stt_ms=0.0, audio_sec=dur, language=self.language or "auto", backend="gemini_stt")

        client = self._get_gemini_client()
        if client is None:
            return None
        t0 = time.perf_counter()
        try:
            from google.genai import types

            wav_bytes = _float32_to_wav_bytes(audio, self.TARGET_SR)
            lang_hint = (
                "Language: Turkish (may include English tech/app words)."
                if self.language == "tr"
                else (
                    "Language: English."
                    if self.language == "en"
                    else "Language: Turkish or English."
                )
            )
            prompt = (
                f"Transcribe the exact human speech in this audio clip. {lang_hint}\n"
                "STRICT RULES:\n"
                "- Output ONLY the exact words clearly spoken by a human.\n"
                "- NEVER invent, guess, or hallucinate words if the audio is silent, static, noise, clicks, breathing, or background music.\n"
                "- If there is NO clear human speech, output exactly: NO_SPEECH"
            )
            resp = client.models.generate_content(
                model=self._gemini_stt_model,
                contents=[types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"), prompt],
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=128,
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                ),
            )
            text = (resp.text or "").strip().strip('"').strip("'").strip()
            low = text.lower().replace("_", " ").strip(".! ")
            if not text or "no speech" in low or low in ("empty", "(empty)", "[silence]", "silence", "none", "null"):
                text = ""
            stt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return TranscriptResult(
                text=text,
                stt_ms=stt_ms,
                audio_sec=dur,
                language=self.language or "auto",
                backend="gemini_stt",
            )
        except Exception as exc:
            self._log(f"Cloud STT warn (falling back to local Whisper): {secret_store.scrub_secrets(str(exc))[:140]}")
            return None

    def transcribe_audio(self, audio: np.ndarray) -> TranscriptResult:
        """Transcribe 16 kHz float32 audio via 100% local Vulkan GPU large-v3-turbo (default), CPU faster-whisper, or opt-in Gemini."""
        dur = round(len(audio) / float(self.TARGET_SR), 2)
        self._emit_state("transcribing")

        # Instant 0 ms acoustic silence gate before hitting any GPU/CPU/cloud STT
        rms = float(np.sqrt(np.mean(audio * audio))) if len(audio) else 0.0
        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if rms < 0.008 or peak < 0.025:
            return TranscriptResult(text="", stt_ms=0.0, audio_sec=dur, language=self.language or "auto", backend="silence_skip")

        # Tier 1: 100% Local RX 6700 XT Vulkan whisper-server.exe (large-v3-turbo-q5_0, ~880ms, 0 API!)
        if self._use_vulkan_stt():
            srv = self._get_vulkan_server()
            if srv is not None and srv.ensure_started():
                try:
                    txt, stt_ms = srv.transcribe(audio, self.language)
                    return TranscriptResult(
                        text=txt,
                        stt_ms=stt_ms,
                        audio_sec=dur,
                        language=self.language or "auto",
                        backend="vulkan_whisper",
                    )
                except Exception as exc:
                    self._log(f"Vulkan STT warn (falling back to CPU faster-whisper): {exc}")

        # Opt-in Cloud Gemini STT (--stt gemini)
        if self._use_gemini_stt():
            cloud_res = self._transcribe_gemini(audio, dur)
            if cloud_res is not None:
                return cloud_res

        # Tier 2: 100% Local CPU faster-whisper fallback
        model = self._ensure_model()
        if model is None:
            return TranscriptResult("", 0.0, dur, error=self._model_error or "Whisper model unavailable")

        t0 = time.perf_counter()
        try:
            segments, info = model.transcribe(
                audio,
                language=self.language,
                beam_size=2,
                best_of=1,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 280},
                condition_on_previous_text=False,
                initial_prompt=(
                    "Chrome, YouTube Music, Spotify, Discord, Unreal Engine, Blender, Minecraft, VS Code, Steam, "
                    "ilk sıradaki şarkıyı aç, şarkıyı başlat, kapat, aç, tıkla, çiz, yaz, ara, aşağı kaydır."
                ),
            )
            raw_text = " ".join(s.text.strip() for s in segments if s.text and s.text.strip()).strip()
            text = _clean_transcript_text(raw_text)
            stt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            lang = getattr(info, "language", self.language or "auto")
            return TranscriptResult(text=text, stt_ms=stt_ms, audio_sec=dur, language=lang, backend=f"local_{self.whisper_model_name}")
        except Exception as exc:
            return TranscriptResult("", round((time.perf_counter() - t0) * 1000.0, 1), dur, error=str(exc))

    def close(self) -> None:
        self._hands_free = False
        self._stop_event.set()
        if self._vulkan_srv is not None:
            self._vulkan_srv.close()
            self._vulkan_srv = None
