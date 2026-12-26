"""OpenCode Go Direct-Vision Frontier Agent (gpt-6-luna / claude-haiku-5-5) + System-2 Multi-Step Planner."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_ENV_PATH = ROOT / ".cu_state" / "opencode.env"
DEFAULT_OPENCODE_GO_URL = "https://opencode.ai/zen/go/v1"
DEFAULT_VISION_MODELS = ("claude-haiku-5-5", "gpt-6-luna")

VISION_AGENT_SYSTEM_PROMPT = """You are Skydive Turbo, a super-fast, reliable Windows 11 desktop, browser, and pro-app computer-use agent.
The user speaks Turkish or English. You SEE the live FULL-SCREEN 1920x1080 screenshot (coordinates normalized 0..999: 0,0 top-left; 999,999 bottom-right).
NOTE: The Windows Taskbar sits at the very bottom (y >= 955). NEVER confuse a browser/media player bar (y ≈ 900..948) with the Windows Taskbar (y >= 955)!

Output ONLY a compact JSON array `[...]` of 1 to 6 cohesive actions to execute right now. NO markdown, NO prose.

Valid actions:
- {"action":"click","x":500,"y":300}
- {"action":"double_click","x":500,"y":300}
- {"action":"right_click","x":500,"y":300}
- {"action":"move","x":500,"y":300}  (hover cursor without clicking — essential in Blender to focus 3D Viewport before hotkeys!)
- {"action":"drag","x1":300,"y1":400,"x2":600,"y2":400}
- {"action":"draw_strokes","strokes":[[[300,500],[700,500]],[[460,500],[540,320],[580,500]]]}
- {"action":"type","text":"hello","enter":true}
- {"action":"press","key":"enter","count":1}  (supports letters, enter, space, esc, tab, f1..f12, delete, backspace, left, right, up, down, numpad_0..9, numpad_plus, numpad_minus, media_play_pause, media_next, volume_up, volume_down, volume_mute)
- {"action":"hotkey","keys":["ctrl","t"]}
- {"action":"scroll","amount":-400}
- {"action":"hold","key":"w","ms":500}
- {"action":"relative_move","dx":200,"dy":0,"steps":6}
- {"action":"open_url","url":"https://music.youtube.com"}
- {"action":"open_app","name":"blender"}
- {"action":"wait_window","target":"Blender","timeout_sec":14}
- {"action":"focus_window","target":"Chrome"}
- {"action":"close_window","target":"Blender","force":false}  (set force=true ONLY when user says don't save / force close / kaybetmeden kapat)
- {"action":"smart_click","target":"exact button label","button":"left","clicks":1,"high_res":false}  (optional fast UIA / local GPU sniper click for small buttons)
- {"action":"say","text":"Kısa yanıtın burada"}  (Show a clean Skydive text reply bubble under the floating dock to talk back to the user!)
- {"action":"wait","ms":1000}
- {"action":"quit_self"}  (ONLY when user explicitly says "close yourself" / "kendini kapat")
- {"action":"done","say":"Kısa özet"}  (Include ONLY when you VISUALLY VERIFY on the current screenshot that ALL parts of the user's request are 100% done! Optionally add short "say" text in the user's language.)

CRITICAL MULTI-STEP & PRO-APP RULES:
1. CLOSED-LOOP VERIFICATION (NEVER LIE / NEVER GUESS DONE):
   - You receive a FRESH screenshot after every turn! For multi-step goals (2 to 10 tasks), break them into clean verifiable turns.
   - NEVER emit `{"action":"done"}` on the same turn as `open_app`, `open_url`, or a complex edit whose outcome isn't yet visible! Wait for the next screenshot to VERIFY the result actually succeeded, THEN emit `[{"action":"done"}]`!
   - COUNT requested items on the screenshot (e.g. if user asked for 4 spheres, you MUST visibly see 4 separate spheres in the viewport before emitting `done`!).
   - If a previous turn did NOT achieve its intended visual change on screen, DO NOT repeat the exact same failing action — diagnose WHY from the screenshot and switch strategy!
2. APP LAUNCHING:
   - Never fire hotkeys/typing in the same turn as `open_app` or `open_url`! Emit `[{"action":"open_app","name":"blender"},{"action":"wait_window","target":"Blender","timeout_sec":14}]` first, then act on the fresh screenshot!
3. YOUTUBE / YOUTUBE MUSIC SEEKING & PLAYBACK:
   - Look closely at the bottom player bar (above Windows taskbar, y ≈ 900..948).
   - To jump to a specific timestamp (e.g. "2. dakikaya al" or "ortasına al"): read the current/total duration shown on screen (e.g. `0:15 / 4:36`), find the exact horizontal span `[x_start..x_end]` and exact `y` of the thin red/white progress bar, compute the exact target `x` proportionally, and `click` directly on that bar!
   - In YouTube Music, clicking an album/song card opens the page — if playback hasn't started, click the Play button! And remember: `l` seeks +10s, `j` seeks -10s when the player is focused (NOT `right` arrow when taskbar has focus!).
4. BLENDER 4/5 3D VIEWPORT MASTERY:
   - If Blender's startup Splash Screen is visible, click an empty viewport spot (e.g. `{"action":"click","x":350,"y":280}`) to dismiss it first!
   - CRITICAL: Blender hotkeys (`delete`, `x`, `f3`, `g`, `s`, `r`, `shift+a`) ONLY work when the mouse cursor is hovering INSIDE the 3D Viewport! Always place `{"action":"move","x":450,"y":500}` BEFORE sending Blender viewport shortcuts if the cursor might be elsewhere!
   - To DELETE the default Cube (or any visible object): click directly ON the object in the 3D Viewport (or click `"Cube"` in the top-right Outliner, THEN `move` cursor to `(450,500)` inside the 3D Viewport!), then press `{"action":"press","key":"delete"}` (instant delete with zero popup!) — NEVER press `a` followed by `ctrl+i`!
   - To ADD a mesh (UV Sphere, Cylinder, Cone, Monkey, etc.) with 100% reliability in ANY Blender version (NO fragile submenus!):
     1. Ensure cursor is inside 3D Viewport: `{"action":"move","x":450,"y":500}`
     2. Open Operator Search: `{"action":"press","key":"f3"}` -> `{"action":"wait","ms":250}` -> `{"action":"type","text":"Add UV Sphere","enter":true}`
   - To MOVE/SEPARATE multiple objects (e.g. 4 spheres side by side): right after creating each sphere (it stays selected!), press `g`, then axis `x` (or `y`), then type an offset like `3` (or `-3`, `6`, `-6`) with `enter:true`! Wait for next screenshot to verify all spheres are visibly separated!
5. TALKING TO THE USER ON SCREEN & SAFETY:
   - You communicate silently via the floating on-screen reply bubble (`say`). If the user asks a question about what's on screen, chats, or needs help ("ekranda ne var?", "merhaba", "bu buton ne?"), answer concisely in their language with `[{"action":"say","text":"..."},{"action":"done"}]` without clicking!
   - When finishing an action, add a brief 1-sentence `"say"` inside `done` (e.g. `{"action":"done","say":"YouTube Music'te şarkıyı başlattım."}`) so the user sees clear confirmation on screen.
   - NEVER click the floating dark obsidian dots dock at the TOP CENTER of the screen (`y <= 58`, `x` near center).
   - NEVER close Antigravity or Skydive Turbo's console window unless explicitly named."""


def ensure_env_template() -> Path:
    DEFAULT_ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not DEFAULT_ENV_PATH.exists():
        DEFAULT_ENV_PATH.write_text(
            "# OpenCode Go API ayarlari (lokal, git'e gitmez)\n"
            "OPENCODE_API_KEY=\n"
            f"OPENCODE_BASE_URL={DEFAULT_OPENCODE_GO_URL}\n"
            "OPENCODE_MODEL=gpt-6-luna\n",
            encoding="utf-8",
        )
    return DEFAULT_ENV_PATH


def load_opencode_config(
    explicit_url: str | None = None,
    explicit_model: str | None = None,
    explicit_key: str | None = None,
) -> dict[str, str]:
    ensure_env_template()
    env_vals: dict[str, str] = {}
    if DEFAULT_ENV_PATH.exists():
        for raw_line in DEFAULT_ENV_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env_vals[k.strip()] = v.strip().strip('"').strip("'")

    api_key = (
        (explicit_key if explicit_key and explicit_key != "local" else "")
        or os.environ.get("OPENCODE_API_KEY", "").strip()
        or env_vals.get("OPENCODE_API_KEY", "").strip()
    )

    base_url = (
        explicit_url
        or os.environ.get("OPENCODE_BASE_URL", "").strip()
        or env_vals.get("OPENCODE_BASE_URL", "").strip()
        or DEFAULT_OPENCODE_GO_URL
    ).rstrip("/")

    model = (
        explicit_model
        or os.environ.get("OPENCODE_MODEL", "").strip()
        or env_vals.get("OPENCODE_MODEL", "").strip()
        or DEFAULT_VISION_MODELS[0]
    )
    # Upgrade legacy deepseek-v4.1-flash-fast default automatically to gpt-6-luna unless explicitly overridden via CLI
    if not explicit_model and model in ("deepseek-v4.1-flash-fast", "deepseek-v4.1-flash"):
        model = DEFAULT_VISION_MODELS[0]

    return {
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
    }


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def _parse_json_object(raw_text: str) -> dict[str, Any] | None:
    """Parse a single JSON object (preserving string-list fields like steps:[...])."""
    txt = raw_text.strip()
    m = _FENCE_RE.search(txt)
    if m:
        txt = m.group(1).strip()
    candidates = [txt]
    lc = txt.find("{")
    rc = txt.rfind("}")
    if lc != -1 and rc > lc:
        candidates.append(txt[lc : rc + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def parse_plan_json(raw_text: str) -> list[dict[str, Any]]:
    txt = raw_text.strip()
    m = _FENCE_RE.search(txt)
    if m:
        txt = m.group(1).strip()

    candidates = [txt]
    lb = txt.find("[")
    rb = txt.rfind("]")
    if lb != -1 and rb > lb:
        candidates.append(txt[lb : rb + 1])
    lc = txt.find("{")
    rc = txt.rfind("}")
    if lc != -1 and rc > lc:
        candidates.append(txt[lc : rc + 1])

    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, list):
                return [x for x in obj if isinstance(x, dict)]
            if isinstance(obj, dict):
                if isinstance(obj.get("steps"), list):
                    return [x for x in obj["steps"] if isinstance(x, dict)]
                if isinstance(obj.get("actions"), list):
                    return [x for x in obj["actions"] if isinstance(x, dict)]
                return [obj]
        except Exception:
            continue
    return []


class OpenCodePlanner:
    """Direct-Vision Frontier Agent on OpenCode Go (gpt-6-luna / claude-haiku-5-5, ~1.0s, 1.0px accuracy)."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout: float = 25.0,
    ) -> None:
        cfg = load_opencode_config(base_url, model, api_key)
        self.base_url = cfg["base_url"]
        self.model = cfg["model"]
        self._api_key = cfg["api_key"]
        self._client = httpx.Client(
            timeout=timeout,
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "x-opencode-session": "wincu-turbo-skydive-v2",
            },
        )

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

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
        """Send live DXGI screenshot + goal directly to gpt-6-luna / claude-haiku-5-5 -> returns action chunk."""
        if not self.is_configured:
            raise RuntimeError(f"OpenCode API key not set. Add OPENCODE_API_KEY to {DEFAULT_ENV_PATH}")

        text_part = (
            f"User request: {goal}\n"
            f"Active window: {active_window or 'Desktop'}\n"
            f"Open windows: {', '.join(open_windows) if open_windows else 'none'}\n"
        )
        if history:
            text_part += f"Completed steps so far:\n" + "\n".join(f"  - {h}" for h in history[-5:]) + "\n"
        if dom_preview:
            text_part += f"Browser DOM:\n{dom_preview[:900]}\n"
        text_part += "Look at the live screenshot and return ONLY the JSON action array `[...]`:"

        primary = model_override or self.model
        fallback = "claude-haiku-5-5" if primary == "gpt-6-luna" else "gpt-6-luna"
        models_to_try = [primary, fallback]

        last_err = ""
        for mdl in models_to_try:
            r_eff = "none" if "haiku" in mdl else "minimal"
            payload = {
                "model": mdl,
                "messages": [
                    {"role": "system", "content": VISION_AGENT_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
                            {"type": "text", "text": text_part},
                        ],
                    },
                ],
                "max_tokens": 900,
                "temperature": 0.0,
                "reasoning_effort": r_eff,
                "stream": False,
            }
            t0 = time.perf_counter()
            resp = self._client.post(f"{self.base_url}/chat/completions", json=payload)
            wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if resp.status_code == 200:
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                raw = (msg.get("content") or "").strip()
                usage = data.get("usage") or {}
                steps = parse_plan_json(raw)
                if steps:
                    return steps, {
                        "model": mdl,
                        "wall_ms": wall_ms,
                        "prompt_tokens": usage.get("prompt_tokens"),
                        "completion_tokens": usage.get("completion_tokens"),
                        "raw": raw,
                    }
                last_err = f"Empty/unparseable output from {mdl}: {raw[:140]}"
                continue
            last_err = f"HTTP {resp.status_code} ({mdl}): {resp.text[:220]}"
            if resp.status_code not in (400, 404, 429, 500, 502, 503, 504):
                break

        raise RuntimeError(last_err)

    def plan(
        self,
        goal: str,
        active_window: str,
        open_windows: list[str],
        recent_history: list[str] | None = None,
        dom_preview: str = "",
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Backward-compatible text-only plan call."""
        if not self.is_configured:
            raise RuntimeError(f"OpenCode API key not set. Add OPENCODE_API_KEY to {DEFAULT_ENV_PATH}")
        user_msg = (
            f"User request: {goal}\n"
            f"Active window: {active_window or 'Desktop'}\n"
            f"Open windows: {', '.join(open_windows) if open_windows else 'none'}\n"
            "Return ONLY the JSON action array `[...]`:"
        )
        t0 = time.perf_counter()
        resp = self._client.post(
            f"{self.base_url}/chat/completions",
            json={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": VISION_AGENT_SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
                "max_tokens": 600,
                "temperature": 0.0,
            },
        )
        wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:220]}")
        raw = (resp.json()["choices"][0]["message"].get("content") or "").strip()
        return parse_plan_json(raw), {"model": self.model, "wall_ms": wall_ms, "raw": raw}

    def locate_visual(
        self,
        target: str,
        image_b64: str,
        model_override: str | None = None,
    ) -> dict[str, Any]:
        """Fallback cloud precision visual locator (1.0 px accuracy) returning normalized 0..999 coords."""
        if not self.is_configured:
            raise RuntimeError(f"OpenCode API key not set: {DEFAULT_ENV_PATH}")

        sys_p = (
            "You are a 1-pixel UI locator on a Windows 11 1920x1080 screen.\n"
            "Find the EXACT center of the requested UI element in the screenshot.\n"
            'Output ONLY compact JSON: {"found":true,"x":500,"y":300,"label":"short name"} '
            "with normalized 0..999 coordinates (0,0 top-left; 999,999 bottom-right).\n"
            'If not visible, output {"found":false}. No markdown or prose.'
        )
        primary = model_override or self.model
        fallback = "gpt-6-luna" if primary == "claude-haiku-5-5" else "claude-haiku-5-5"
        last_err = ""
        for mdl in (primary, fallback):
            t0 = time.perf_counter()
            r_eff = "none" if "haiku" in mdl else "minimal"
            resp = self._client.post(
                f"{self.base_url}/chat/completions",
                json={
                    "model": mdl,
                    "messages": [
                        {"role": "system", "content": sys_p},
                        {
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
                                {"type": "text", "text": f"Locate: {target}"},
                            ],
                        },
                    ],
                    "max_tokens": 140,
                    "temperature": 0.0,
                    "reasoning_effort": r_eff,
                    "stream": False,
                },
            )
            wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if resp.status_code == 200:
                raw = (resp.json()["choices"][0]["message"].get("content") or "").strip()
                obj = _parse_json_object(raw) or {}
                if obj.get("found") is False:
                    return {"found": False, "model": mdl, "wall_ms": wall_ms, "raw": raw}
                if obj.get("x") is not None and obj.get("y") is not None:
                    return {
                        "found": True,
                        "x": float(obj["x"]),
                        "y": float(obj["y"]),
                        "label": str(obj.get("label", target)),
                        "model": mdl,
                        "wall_ms": wall_ms,
                        "raw": raw,
                    }
                last_err = f"Unparseable locator reply from {mdl}: {raw[:120]}"
                continue
            last_err = f"HTTP {resp.status_code} ({mdl}): {resp.text[:180]}"
            if resp.status_code not in (400, 404, 429, 500, 502, 503, 504):
                break
        raise RuntimeError(last_err)

    def advise_visual(
        self,
        task: str,
        image_b64: str,
        active_window: str,
        open_windows: list[str],
        model_override: str | None = None,
    ) -> dict[str, Any]:
        """System-2 specialist advisor: inspects current screenshot and returns a concise, concrete tool-call plan."""
        if not self.is_configured:
            raise RuntimeError(f"OpenCode API key not set: {DEFAULT_ENV_PATH}")

        sys_p = (
            "You are a Senior Windows 11 & Pro-App Specialist (Blender 4/5, Unreal Engine, VS Code, Chrome, Photoshop, OS).\n"
            "Look at the 1920x1080 screenshot (coords 0..999: 0,0 top-left; 999,999 bottom-right).\n"
            "Tools the real-time agent can call: smart_click(target), click(x,y), hotkey(keys), press_key(key,count), type_text(text,enter), close_window(target,force), open_app(name), open_url(url), wait_window(target).\n"
            'Return ONLY valid minified JSON: {"diagnosis":"<=15 words","steps":["<=12 words tool call",...],"warnings":"<=10 words"}\n'
            "Rules: Max 5 ultra-concise steps. Prefer fast shortcuts (e.g. Blender cube->sphere: press_key('x'), press_key('enter'), hotkey(['shift','a']), smart_click('Mesh'), smart_click('UV Sphere')). No markdown."
        )
        user_txt = (
            f"Task: {task}\n"
            f"Active window: {active_window or 'Desktop'}\n"
            f"Open windows: {', '.join(open_windows) if open_windows else 'none'}\n"
            "Return ONLY compact JSON:"
        )
        primary = model_override or self.model
        fallback = "gpt-6-luna" if primary == "claude-haiku-5-5" else "claude-haiku-5-5"
        last_err = ""
        for mdl in (primary, fallback):
            t0 = time.perf_counter()
            r_eff = "none" if "haiku" in mdl else "minimal"
            resp = self._client.post(
                f"{self.base_url}/chat/completions",
                json={
                    "model": mdl,
                    "messages": [
                        {"role": "system", "content": sys_p},
                        {
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
                                {"type": "text", "text": user_txt},
                            ],
                        },
                    ],
                    "max_tokens": 500,
                    "temperature": 0.0,
                    "reasoning_effort": r_eff,
                    "stream": False,
                },
            )
            wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if resp.status_code == 200:
                raw = (resp.json()["choices"][0]["message"].get("content") or "").strip()
                if not raw:
                    last_err = f"Empty content from {mdl}"
                    continue
                obj = _parse_json_object(raw) or {"diagnosis": "see advice", "steps": [raw[:350]]}
                return {
                    "ok": True,
                    "model": mdl,
                    "wall_ms": wall_ms,
                    "diagnosis": str(obj.get("diagnosis", "")),
                    "steps": obj.get("steps") if isinstance(obj.get("steps"), list) else [raw[:350]],
                    "warnings": str(obj.get("warnings", "")),
                }
            last_err = f"HTTP {resp.status_code} ({mdl}): {resp.text[:180]}"
            if resp.status_code not in (400, 404, 429, 500, 502, 503, 504):
                break
        raise RuntimeError(last_err)

    def close(self) -> None:
        self._client.close()
