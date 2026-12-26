"""Persistent keep-alive OpenAI-compatible VLM client + local llama.cpp Vulkan server manager."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess
import time
from typing import Any

import httpx


@dataclass
class InferenceResult:
    text: str
    wall_ms: float
    prompt_ms: float | None = None
    predicted_ms: float | None = None
    prompt_tokens: int | None = None
    predicted_tokens: int | None = None
    cache_tokens: int | None = None
    prompt_tps: float | None = None
    decode_tps: float | None = None
    raw_usage: dict[str, Any] | None = None
    reasoning_content: str | None = None


class VLMClient:
    """Keep-alive HTTP client for local llama-server (RX 6700 XT) and fast cloud APIs (Cerebras/Groq/Gemini/OpenAI)."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8081/v1",
        model: str = "holo-3.1-4b",
        api_key: str = "local",
        timeout: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self._client = httpx.Client(
            timeout=timeout,
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
            headers={"Authorization": f"Bearer {api_key}"},
        )

    def health(self) -> bool:
        root = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        try:
            r = self._client.get(f"{root}/health", timeout=2.0)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        try:
            r = self._client.get(f"{self.base_url}/models", timeout=2.0)
            return r.status_code == 200
        except Exception:
            return False

    def complete(
        self,
        system_prompt: str,
        user_text: str,
        image_b64: str | None = None,
        image_mime: str = "image/jpeg",
        max_tokens: int = 48,
        temperature: float = 0.0,
        enable_thinking: bool = False,
        stop: list[str] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> InferenceResult:
        if image_b64:
            user_content: Any = [
                {"type": "image_url", "image_url": {"url": f"data:{image_mime};base64,{image_b64}"}},
                {"type": "text", "text": user_text},
            ]
        else:
            user_content = user_text

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
            "stream": False,
        }
        if stop:
            payload["stop"] = stop

        # llama.cpp supports chat_template_kwargs={"enable_thinking": false} for Qwen3 / Qwen3.5 / Holo-3.1
        if "127.0.0.1" in self.base_url or "localhost" in self.base_url:
            payload["chat_template_kwargs"] = {"enable_thinking": bool(enable_thinking)}
            payload["cache_prompt"] = True

        if extra_body:
            payload.update(extra_body)

        t0 = time.perf_counter()
        resp = self._client.post(f"{self.base_url}/chat/completions", json=payload)
        wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if resp.status_code != 200:
            raise RuntimeError(f"VLM HTTP {resp.status_code}: {resp.text[:400]}")

        data = resp.json()
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning_content")

        timings = data.get("timings") or {}
        usage = data.get("usage") or {}

        return InferenceResult(
            text=content.strip(),
            wall_ms=wall_ms,
            prompt_ms=round(float(timings["prompt_ms"]), 2) if "prompt_ms" in timings else None,
            predicted_ms=round(float(timings["predicted_ms"]), 2) if "predicted_ms" in timings else None,
            prompt_tokens=int(timings.get("prompt_n", usage.get("prompt_tokens", 0))) or None,
            predicted_tokens=int(timings.get("predicted_n", usage.get("completion_tokens", 0))) or None,
            cache_tokens=int(timings["cache_n"]) if "cache_n" in timings else None,
            prompt_tps=round(float(timings["prompt_per_second"]), 1) if "prompt_per_second" in timings else None,
            decode_tps=round(float(timings["predicted_per_second"]), 1) if "predicted_per_second" in timings else None,
            raw_usage=usage or None,
            reasoning_content=reasoning,
        )

    def close(self) -> None:
        self._client.close()


class LlamaServerManager:
    """Manages local llama-server.exe process for RX 6700 XT Vulkan multimodal inference."""

    def __init__(
        self,
        server_exe: Path,
        model_path: Path,
        mmproj_path: Path | None = None,
        host: str = "127.0.0.1",
        port: int = 8081,
        ctx_size: int = 4096,
        gpu_layers: int = 99,
        parallel: int = 1,
        flash_attn: str = "on",
        image_min_tokens: int | None = None,
        image_max_tokens: int | None = None,
    ) -> None:
        self.server_exe = Path(server_exe)
        self.model_path = Path(model_path)
        self.mmproj_path = Path(mmproj_path) if mmproj_path else None
        self.host = host
        self.port = port
        self.ctx_size = ctx_size
        self.gpu_layers = gpu_layers
        self.parallel = parallel
        self.flash_attn = flash_attn
        self.image_min_tokens = image_min_tokens
        self.image_max_tokens = image_max_tokens
        self.proc: subprocess.Popen[bytes] | None = None
        self.log_path: Path | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    def start(self, wait_timeout: float = 90.0, log_path: Path | None = None) -> None:
        if not self.server_exe.exists():
            raise FileNotFoundError(f"llama-server.exe not found: {self.server_exe}")
        if not self.model_path.exists():
            raise FileNotFoundError(f"Model GGUF not found: {self.model_path}")

        cmd = [
            str(self.server_exe),
            "-m",
            str(self.model_path),
            "--host",
            self.host,
            "--port",
            str(self.port),
            "-ngl",
            str(self.gpu_layers),
            "-c",
            str(self.ctx_size),
            "-np",
            str(self.parallel),
            "-fa",
            self.flash_attn,
            "--jinja",
            "--no-webui",
        ]
        if self.mmproj_path and self.mmproj_path.exists():
            cmd.extend(["--mmproj", str(self.mmproj_path)])
        if self.image_min_tokens is not None:
            cmd.extend(["--image-min-tokens", str(self.image_min_tokens)])
        if self.image_max_tokens is not None:
            cmd.extend(["--image-max-tokens", str(self.image_max_tokens)])

        self.log_path = log_path
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_fh = open(log_path, "wb")
            stdout_dst: Any = log_fh
            stderr_dst: Any = subprocess.STDOUT
        else:
            log_fh = None
            stdout_dst = subprocess.DEVNULL
            stderr_dst = subprocess.DEVNULL

        self.proc = subprocess.Popen(cmd, stdout=stdout_dst, stderr=stderr_dst)
        self._log_fh = log_fh

        client = VLMClient(base_url=self.base_url)
        deadline = time.monotonic() + wait_timeout
        try:
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    tail = ""
                    if log_path and log_path.exists():
                        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
                    raise RuntimeError(f"llama-server exited early (rc={self.proc.returncode}):\n{tail}")
                if client.health():
                    return
                time.sleep(0.35)
            raise TimeoutError(f"llama-server did not become healthy within {wait_timeout}s")
        finally:
            client.close()

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5.0)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
        if getattr(self, "_log_fh", None) is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None

    def __enter__(self) -> "LlamaServerManager":
        self.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.stop()
