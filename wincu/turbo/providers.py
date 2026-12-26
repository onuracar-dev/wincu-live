"""Universal BYOM Vision Planner supporting Gemini, OpenAI, Anthropic, OpenRouter, OpenCode, DeepSeek, Ollama, LM Studio, and Custom endpoints."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from . import app_notes, opencode_planner, secret_store

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-3.1-flash-lite",
        "protocol": "openai_compat",
    },
    "opencode": {
        "label": "OpenCode Go",
        "base_url": "https://opencode.ai/zen/go/v1",
        "default_model": "claude-haiku-5-5",
        "protocol": "openai_compat",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4.1-mini",
        "protocol": "openai_compat",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-haiku-5-5",
        "protocol": "anthropic",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "anthropic/claude-haiku-5.5",
        "protocol": "openai_compat",
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "protocol": "openai_compat",
    },
    "ollama": {
        "label": "Ollama (Local)",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen3-vl:8b",
        "protocol": "openai_compat",
    },
    "lmstudio": {
        "label": "LM Studio (Local)",
        "base_url": "http://127.0.0.1:1234/v1",
        "default_model": "local-model",
        "protocol": "openai_compat",
    },
    "custom": {
        "label": "Custom OpenAI-Compatible",
        "base_url": "http://127.0.0.1:8081/v1",
        "default_model": "local-model",
        "protocol": "openai_compat",
    },
}

LOCAL_PROVIDERS = {"ollama", "lmstudio", "custom"}

GUIDE_SYSTEM_PROMPT = (
    "You are a Windows 11 Visual Guide tutor. NEVER perform clicks or typing — ONLY show the user where to look or click!\n"
    "Look at the 1920x1080 screenshot (normalized coordinates 0..999: 0,0 top-left; 999,999 bottom-right).\n"
    'Return ONLY compact minified JSON: {"found":true,"shape":"arrow|circle|box","x":500,"y":300,"w":80,"h":36,"label":"short pointer label","explanation":"1-sentence helpful guide in the user language"}\n'
    'If the requested UI target is not visible, return {"found":false,"explanation":"brief guidance on where to open it"}. No markdown.'
)


class UniversalVisionPlanner:
    """Drop-in BYOM replacement/superset of OpenCodePlanner supporting any cloud or local vision model."""

    def __init__(
        self,
        provider: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout: float = 28.0,
    ) -> None:
        self._explicit_provider = (provider or "").strip().lower()
        self._explicit_url = (base_url or "").strip()
        self._explicit_model = (model or "").strip()
        self._explicit_key = (api_key or "").strip()
        self.timeout = timeout
        self._client = httpx.Client(
            timeout=timeout,
            limits=httpx.Limits(max_keepalive_connections=6, max_connections=12),
        )
        self.provider = ""
        self.base_url = ""
        self.model = ""
        self._api_key = ""
        self.protocol = "openai_compat"
        self.reload_config()

    def reload_config(self) -> None:
        """Hot-reload active provider, model, base URL, and DPAPI/env key without restarting."""
        settings = secret_store.load_settings()
        prov = self._explicit_provider or str(settings.get("planner_provider", "auto")).strip().lower()
        if not prov or prov == "auto":
            # Auto-select first configured provider in fastest-best order
            for cand in ("opencode", "gemini", "openrouter", "anthropic", "openai", "deepseek"):
                if secret_store.get_secret(cand):
                    prov = cand
                    break
            else:
                prov = "opencode"

        preset = PROVIDER_PRESETS.get(prov, PROVIDER_PRESETS["custom"])
        self.provider = prov
        self.protocol = preset["protocol"]
        self.base_url = (
            self._explicit_url
            or (str(settings.get("planner_base_url", "")).strip() if prov == settings.get("planner_provider") else "")
            or preset["base_url"]
        ).rstrip("/")
        self.model = (
            self._explicit_model
            or (str(settings.get("planner_model", "")).strip() if prov == settings.get("planner_provider") else "")
            or preset["default_model"]
        )
        if prov == "opencode" and not self._explicit_url:
            legacy = opencode_planner.load_opencode_config(self._explicit_url or None, self._explicit_model or None, self._explicit_key or None)
            self.base_url = legacy["base_url"]
            if not self._explicit_model and not settings.get("planner_model"):
                self.model = legacy["model"]
        self._api_key = secret_store.get_secret(prov, explicit=self._explicit_key or None)

    @property
    def is_configured(self) -> bool:
        if self.provider in LOCAL_PROVIDERS:
            return bool(self.base_url)
        return bool(self._api_key)

    def _call_chat(
        self,
        *,
        system_prompt: str,
        user_text: str,
        image_b64: str | None = None,
        model_override: str | None = None,
        max_tokens: int = 800,
        temperature: float = 0.0,
    ) -> tuple[str, dict[str, Any]]:
        if not self.is_configured:
            raise RuntimeError(f"API key not configured for provider '{self.provider}'. Open Settings (⚙) to add a key.")

        mdl = model_override or self.model
        t0 = time.perf_counter()

        # Native Anthropic Messages API path
        if self.protocol == "anthropic":
            content: Any
            if image_b64:
                content = [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64}},
                    {"type": "text", "text": user_text},
                ]
            else:
                content = user_text
            headers = {
                "x-api-key": self._api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
            resp = self._client.post(
                f"{self.base_url}/messages",
                headers=headers,
                json={
                    "model": mdl,
                    "system": system_prompt,
                    "max_tokens": int(max_tokens),
                    "temperature": float(temperature),
                    "messages": [{"role": "user", "content": content}],
                },
            )
            wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if resp.status_code != 200:
                raise RuntimeError(secret_store.scrub_secrets(f"HTTP {resp.status_code} ({mdl}): {resp.text[:220]}", [self._api_key]))
            data = resp.json()
            parts = [p.get("text", "") for p in (data.get("content") or []) if p.get("type") == "text"]
            raw = "\n".join(parts).strip()
            usage = data.get("usage") or {}
            return raw, {
                "provider": self.provider,
                "model": mdl,
                "wall_ms": wall_ms,
                "prompt_tokens": usage.get("input_tokens"),
                "completion_tokens": usage.get("output_tokens"),
                "raw": raw,
            }

        # OpenAI-Compatible Chat Completions path (OpenCode, Gemini OpenAI endpoint, OpenAI, OpenRouter, DeepSeek, Ollama, LM Studio)
        if image_b64:
            u_content: Any = [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
                {"type": "text", "text": user_text},
            ]
        else:
            u_content = user_text

        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        if self.provider == "opencode":
            headers["x-opencode-session"] = "wincu-live-v2"
        elif self.provider == "openrouter":
            headers["HTTP-Referer"] = "https://github.com/onuracar-dev/wincu-live"
            headers["X-Title"] = "wincu-live"

        payload: dict[str, Any] = {
            "model": mdl,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": u_content},
            ],
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
            "stream": False,
        }
        # Disable wasteful hidden reasoning tokens on fast vision planners when supported
        if self.provider == "opencode":
            ml = mdl.lower()
            payload["reasoning_effort"] = "none" if ("haiku" in ml or "deepseek" in ml) else "minimal"
        elif self.provider == "gemini" and "flash" in mdl.lower():
            payload["reasoning_effort"] = "minimal"

        resp = self._client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
        wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if resp.status_code == 400 and "reasoning_effort" in payload:
            # Gracefully retry without reasoning_effort for endpoints that reject unknown params
            payload.pop("reasoning_effort", None)
            t0 = time.perf_counter()
            resp = self._client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
            wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        if resp.status_code != 200:
            raise RuntimeError(secret_store.scrub_secrets(f"HTTP {resp.status_code} ({self.provider}:{mdl}): {resp.text[:220]}", [self._api_key]))

        data = resp.json()
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        raw = (msg.get("content") or "").strip()
        usage = data.get("usage") or {}
        return raw, {
            "provider": self.provider,
            "model": mdl,
            "wall_ms": wall_ms,
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "raw": raw,
        }

    def _model_candidates(self, model_override: str | None) -> list[str]:
        primary = model_override or self.model
        if self.provider == "opencode":
            if primary in ("claude-haiku-5-5", "gpt-6-luna"):
                fb = "claude-haiku-5-5" if primary == "gpt-6-luna" else "gpt-6-luna"
                return [primary, fb]
            return [primary]
        if self.provider == "gemini":
            cands = [primary, "gemini-3.1-flash-lite-preview", "gemini-2.5-flash-lite", "gemini-2.5-flash"]
            out: list[str] = []
            for c in cands:
                if c and c not in out:
                    out.append(c)
            return out
        return [primary]

    def act_visual(
        self,
        goal: str,
        image_b64: str,
        active_window: str,
        open_windows: list[str],
        history: list[str] | None = None,
        model_override: str | None = None,
        dom_preview: str = "",
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Closed-loop vision action planner with automatic scoped per-app notes injection."""
        text_part = (
            f"User request: {goal}\n"
            f"Active window: {active_window or 'Desktop'}\n"
            f"Open windows: {', '.join(open_windows) if open_windows else 'none'}\n"
        )
        scoped_notes = app_notes.get_notes_for_active_window(active_window)
        if scoped_notes:
            text_part += "User notes for this app:\n" + "\n".join(f"  * {n}" for n in scoped_notes) + "\n"
        if history:
            text_part += "Completed steps so far:\n" + "\n".join(f"  - {h}" for h in history[-5:]) + "\n"
        if dom_preview:
            text_part += f"Browser DOM:\n{dom_preview[:900]}\n"
        text_part += "Look at the live screenshot and return ONLY the JSON action array `[...]`:"

        last_err = ""
        for mdl in self._model_candidates(model_override):
            try:
                raw, meta = self._call_chat(
                    system_prompt=opencode_planner.VISION_AGENT_SYSTEM_PROMPT,
                    user_text=text_part,
                    image_b64=image_b64,
                    model_override=mdl,
                    max_tokens=900,
                    temperature=0.0,
                )
                steps = opencode_planner.parse_plan_json(raw)
                if steps:
                    if not model_override and mdl != self.model:
                        self.model = mdl
                    return steps, meta
                last_err = f"Empty/unparseable output from {mdl}: {raw[:120]}"
            except Exception as exc:
                last_err = str(exc)
        raise RuntimeError(last_err)

    def locate_visual(self, target: str, image_b64: str, model_override: str | None = None) -> dict[str, Any]:
        sys_p = (
            "You are a 1-pixel UI locator on a Windows 11 1920x1080 screen.\n"
            "Find the EXACT center of the requested UI element in the screenshot.\n"
            'Output ONLY compact JSON: {"found":true,"x":500,"y":300,"label":"short name"} '
            "with normalized 0..999 coordinates (0,0 top-left; 999,999 bottom-right).\n"
            'If not visible, output {"found":false}. No markdown or prose.'
        )
        last_err = ""
        for mdl in self._model_candidates(model_override):
            try:
                raw, meta = self._call_chat(
                    system_prompt=sys_p,
                    user_text=f"Locate: {target}",
                    image_b64=image_b64,
                    model_override=mdl,
                    max_tokens=140,
                    temperature=0.0,
                )
                obj = opencode_planner._parse_json_object(raw) or {}
                if obj.get("found") is False:
                    if not model_override and mdl != self.model:
                        self.model = mdl
                    return {"found": False, "model": mdl, "wall_ms": meta["wall_ms"], "raw": raw}
                if obj.get("x") is not None and obj.get("y") is not None:
                    if not model_override and mdl != self.model:
                        self.model = mdl
                    return {
                        "found": True,
                        "x": float(obj["x"]),
                        "y": float(obj["y"]),
                        "label": str(obj.get("label", target)),
                        "model": mdl,
                        "wall_ms": meta["wall_ms"],
                        "raw": raw,
                    }
                last_err = f"Unparseable locator reply from {mdl}: {raw[:120]}"
            except Exception as exc:
                last_err = str(exc)
        raise RuntimeError(last_err)

    def guide_visual(
        self,
        goal: str,
        image_b64: str,
        active_window: str,
        model_override: str | None = None,
    ) -> dict[str, Any]:
        """Guide Mode visual tutor: locates the button/region and returns overlay arrow/circle/callout without acting."""
        last_err = ""
        for mdl in self._model_candidates(model_override):
            try:
                raw, meta = self._call_chat(
                    system_prompt=GUIDE_SYSTEM_PROMPT,
                    user_text=f"Active window: {active_window or 'Desktop'}\nUser asks: {goal}\nReturn ONLY compact JSON:",
                    image_b64=image_b64,
                    model_override=mdl,
                    max_tokens=220,
                    temperature=0.0,
                )
                if not model_override and mdl != self.model:
                    self.model = mdl
                obj = opencode_planner._parse_json_object(raw) or {"found": False, "explanation": raw[:180]}
                return {
                    "ok": True,
                    "found": bool(obj.get("found", obj.get("x") is not None)),
                    "shape": str(obj.get("shape", "arrow")),
                    "x": float(obj["x"]) if obj.get("x") is not None else None,
                    "y": float(obj["y"]) if obj.get("y") is not None else None,
                    "w": float(obj.get("w", 90)),
                    "h": float(obj.get("h", 40)),
                    "label": str(obj.get("label", goal[:28])),
                    "explanation": str(obj.get("explanation", "")),
                    "model": meta["model"],
                    "wall_ms": meta["wall_ms"],
                }
            except Exception as exc:
                last_err = str(exc)
        raise RuntimeError(last_err)

    def advise_visual(
        self,
        task: str,
        image_b64: str,
        active_window: str,
        open_windows: list[str],
        model_override: str | None = None,
    ) -> dict[str, Any]:
        sys_p = (
            "You are a Senior Windows 11 & Pro-App Specialist (Blender 4/5, Unreal Engine, VS Code, Chrome, Photoshop, OS).\n"
            "Look at the 1920x1080 screenshot (coords 0..999: 0,0 top-left; 999,999 bottom-right).\n"
            'Return ONLY valid minified JSON: {"diagnosis":"<=15 words","steps":["<=12 words tool call",...],"warnings":"<=10 words"}\n'
            "Max 5 ultra-concise steps. No markdown."
        )
        scoped_notes = app_notes.get_notes_for_active_window(active_window)
        user_txt = (
            f"Task: {task}\n"
            f"Active window: {active_window or 'Desktop'}\n"
            f"Open windows: {', '.join(open_windows) if open_windows else 'none'}\n"
            + (f"App notes: {'; '.join(scoped_notes)}\n" if scoped_notes else "")
            + "Return ONLY compact JSON:"
        )
        raw, meta = self._call_chat(
            system_prompt=sys_p,
            user_text=user_txt,
            image_b64=image_b64,
            model_override=model_override,
            max_tokens=480,
            temperature=0.0,
        )
        obj = opencode_planner._parse_json_object(raw) or {"diagnosis": "see advice", "steps": [raw[:300]]}
        return {
            "ok": True,
            "model": meta["model"],
            "wall_ms": meta["wall_ms"],
            "diagnosis": str(obj.get("diagnosis", "")),
            "steps": obj.get("steps") if isinstance(obj.get("steps"), list) else [raw[:300]],
            "warnings": str(obj.get("warnings", "")),
        }

    def ping(self) -> dict[str, Any]:
        """Short 16-token text connectivity check for `wincu-live doctor --ping`."""
        last_err = ""
        for mdl in self._model_candidates(None):
            try:
                raw, meta = self._call_chat(
                    system_prompt="Reply with only OK.",
                    user_text="ping",
                    image_b64=None,
                    model_override=mdl,
                    max_tokens=16,
                    temperature=0.0,
                )
                if mdl != self.model:
                    self.model = mdl
                return {"ok": bool(raw), "provider": self.provider, "model": meta["model"], "wall_ms": meta["wall_ms"], "reply": raw[:32]}
            except Exception as exc:
                last_err = str(exc)[:180]
        return {"ok": False, "provider": self.provider, "model": self.model, "error": last_err}

    def list_local_models(self) -> list[str]:
        """Discover live model IDs from local Ollama / LM Studio / llama-server `/models`."""
        try:
            headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
            r = self._client.get(f"{self.base_url}/models", headers=headers, timeout=2.5)
            if r.status_code != 200:
                return []
            items = r.json().get("data") or []
            return [str(m.get("id")) for m in items if isinstance(m, dict) and m.get("id")]
        except Exception:
            return []

    def close(self) -> None:
        self._client.close()
