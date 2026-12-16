"""Phase 1 Zero-Pixel Fast Path: Cached shallow UIA + Chrome DevTools Protocol (CDP) DOM extractor."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from .. import state, uia_helper, win32_core

# Processes known to render custom GPU/OpenGL/Vulkan/DirectX canvases without useful UIA trees
VISUAL_ONLY_PROCESSES = {
    "unrealeditor.exe",
    "unrealengine.exe",
    "blender.exe",
    "javaw.exe",
    "java.exe",
    "minecraft.windows.exe",
    "league of legends.exe",
    "valorant-win64-shipping.exe",
    "cs2.exe",
    "unity.exe",
    "godot.exe",
    "godot_windows.exe",
    "houdini.exe",
    "maya.exe",
    "3dsmax.exe",
    "photoshop.exe",
    "resolve.exe",
}

BROWSER_PROCESSES = {
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
    "opera.exe",
    "vivaldi.exe",
    "arc.exe",
}

_CDP_EXTRACT_JS = r"""
(() => {
  const sel = 'a,button,input,textarea,select,[role="button"],[role="link"],[role="tab"],[role="menuitem"],[role="checkbox"],[contenteditable="true"]';
  const nodes = Array.from(document.querySelectorAll(sel));
  const out = [];
  const vw = window.innerWidth, vh = window.innerHeight;
  const sx = window.screenX || 0;
  const sy = (window.screenY || 0) + (window.outerHeight - window.innerHeight);
  let idx = 1;
  for (const el of nodes) {
    if (out.length >= 90) break;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    if (r.bottom < 0 || r.right < 0 || r.top > vh || r.left > vw) continue;
    const style = window.getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none' || style.opacity === '0') continue;
    const name = (el.getAttribute('aria-label') || el.innerText || el.value || el.placeholder || el.title || '').replace(/\s+/g, ' ').trim().slice(0, 72);
    if (!name && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') continue;
    el.setAttribute('data-wincu-id', String(idx));
    const cx = Math.round(sx + r.left + r.width / 2);
    const cy = Math.round(sy + r.top + r.height / 2);
    out.push({
      id: idx,
      type: (el.getAttribute('role') || el.tagName).toLowerCase(),
      name: name,
      value: (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') ? String(el.value || '').slice(0, 60) : '',
      rect: {x: Math.round(sx + r.left), y: Math.round(sy + r.top), width: Math.round(r.width), height: Math.round(r.height)},
      center: [cx, cy],
      source: 'cdp'
    });
    idx++;
  }
  return JSON.stringify({url: location.href, title: document.title, count: out.length, elements: out});
})()
"""


def format_elements_compact(elements: list[dict[str, Any]], max_items: int = 75) -> str:
    """Serialize UIA/CDP elements into ultra-compact token-minimal lines (~60% fewer tokens than JSON)."""
    lines: list[str] = []
    for el in elements[:max_items]:
        cx, cy = el.get("center", [0, 0])
        et = str(el.get("type", "El"))[:12]
        name = str(el.get("name", "")).replace("\n", " ").strip()[:64]
        val = str(el.get("value", "")).replace("\n", " ").strip()[:40]
        if val:
            lines.append(f'[{el["id"]}] {et} "{name}" val="{val}" ({cx},{cy})')
        else:
            lines.append(f'[{el["id"]}] {et} "{name}" ({cx},{cy})')
    return "\n".join(lines)


class CDPClient:
    """Zero-pixel Chrome/Edge DevTools Protocol client for sub-15 ms DOM extraction & direct clicks."""

    def __init__(self, host: str = "127.0.0.1", port: int = 9222, timeout: float = 0.25) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._http = httpx.Client(timeout=timeout)
        self._ws: Any = None
        self._ws_url: str | None = None
        self._req_id = 0

    def list_pages(self) -> list[dict[str, Any]]:
        try:
            r = self._http.get(f"http://{self.host}:{self.port}/json")
            if r.status_code != 200:
                return []
            return [p for p in r.json() if p.get("type") == "page" and p.get("webSocketDebuggerUrl")]
        except Exception:
            return []

    def is_available(self) -> bool:
        return len(self.list_pages()) > 0

    def _ensure_ws(self, url_hint: str | None = None) -> bool:
        pages = self.list_pages()
        if not pages:
            return False
        target = pages[0]
        if url_hint:
            hl = url_hint.lower()
            for p in pages:
                if hl in (p.get("title", "") + " " + p.get("url", "")).lower():
                    target = p
                    break
        ws_url = target["webSocketDebuggerUrl"]
        if self._ws is not None and self._ws_url == ws_url:
            return True
        self.close_ws()
        try:
            import websocket  # websocket-client

            self._ws = websocket.create_connection(ws_url, timeout=1.5)
            self._ws_url = ws_url
            return True
        except Exception:
            self._ws = None
            self._ws_url = None
            return False

    def _cdp_call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._ws is None:
            raise RuntimeError("CDP WebSocket not connected")
        self._req_id += 1
        req_id = self._req_id
        self._ws.send(json.dumps({"id": req_id, "method": method, "params": params or {}}))
        deadline = time.perf_counter() + 2.0
        while time.perf_counter() < deadline:
            raw = self._ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                return msg
        raise TimeoutError(f"CDP call timed out: {method}")

    def extract_dom(self, title_hint: str | None = None) -> dict[str, Any] | None:
        """Extract visible interactive DOM elements with coordinates in ~5-15 ms."""
        t0 = time.perf_counter()
        if not self._ensure_ws(title_hint):
            return None
        try:
            resp = self._cdp_call("Runtime.evaluate", {"expression": _CDP_EXTRACT_JS, "returnByValue": True})
            val = resp.get("result", {}).get("result", {}).get("value")
            if not val:
                return None
            data = json.loads(val)
            data["extract_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            data["compact"] = format_elements_compact(data.get("elements", []))
            return data
        except Exception:
            self.close_ws()
            return None

    def click_id(self, element_id: int) -> bool:
        """Direct zero-pixel JS click on data-wincu-id element (instant, zero mouse move)."""
        if self._ws is None and not self._ensure_ws():
            return False
        js = (
            f"(() => {{ const e = document.querySelector('[data-wincu-id=\"{int(element_id)}\"]'); "
            f"if (!e) return false; e.focus(); e.click(); return true; }})()"
        )
        try:
            resp = self._cdp_call("Runtime.evaluate", {"expression": js, "returnByValue": True})
            return bool(resp.get("result", {}).get("result", {}).get("value"))
        except Exception:
            self.close_ws()
            return False

    def type_id(self, element_id: int, text: str) -> bool:
        """Direct zero-pixel focus & input injection via CDP."""
        if self._ws is None and not self._ensure_ws():
            return False
        safe_txt = json.dumps(text)
        js = (
            f"(() => {{ const e = document.querySelector('[data-wincu-id=\"{int(element_id)}\"]'); "
            f"if (!e) return false; e.focus(); e.value = {safe_txt}; "
            f"e.dispatchEvent(new Event('input', {{bubbles:true}})); "
            f"e.dispatchEvent(new Event('change', {{bubbles:true}})); return true; }})()"
        )
        try:
            resp = self._cdp_call("Runtime.evaluate", {"expression": js, "returnByValue": True})
            return bool(resp.get("result", {}).get("result", {}).get("value"))
        except Exception:
            self.close_ws()
            return False

    def close_ws(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
        self._ws = None
        self._ws_url = None

    def close(self) -> None:
        self.close_ws()
        try:
            self._http.close()
        except Exception:
            pass


class LiveUIACache:
    """Fast TTL-cached shallow UIA tree + process classifier for Phase 1 vs Phase 2 routing."""

    def __init__(self, ttl_ms: float = 450.0, uia_timeout_ms: float = 220.0, max_elements: int = 80) -> None:
        self.ttl_ms = ttl_ms
        self.uia_timeout_ms = uia_timeout_ms
        self.max_elements = max_elements
        self._cache_key: tuple[int, str, int, int] | None = None
        self._cache_ts: float = 0.0
        self._cache_data: dict[str, Any] | None = None

    def invalidate(self) -> None:
        self._cache_key = None
        self._cache_ts = 0.0
        self._cache_data = None

    @staticmethod
    def is_visual_only_process(process_name: str) -> bool:
        return (process_name or "").strip().lower() in VISUAL_ONLY_PROCESSES

    @staticmethod
    def is_browser_process(process_name: str) -> bool:
        return (process_name or "").strip().lower() in BROWSER_PROCESSES

    def get_snapshot(
        self,
        window_query: str | None = None,
        force_refresh: bool = False,
        cdp: CDPClient | None = None,
    ) -> dict[str, Any]:
        """Return fastest structured snapshot (CDP -> cached UIA -> visual_only hint)."""
        t0 = time.perf_counter()
        win32_core.enable_dpi_awareness()

        if window_query:
            win = win32_core.find_window(window_query)
        else:
            hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
            win = win32_core.get_window_info(hwnd) if hwnd else None

        if not win:
            return {
                "route": "phase2_visual",
                "reason": "no_foreground_window",
                "window": None,
                "elements": [],
                "compact": "",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        proc = (win.get("process") or "").lower()
        if self.is_visual_only_process(proc):
            return {
                "route": "phase2_visual",
                "reason": f"visual_only_process:{proc}",
                "window": win,
                "elements": [],
                "compact": "",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        # 1. Try CDP zero-pixel DOM first when foreground is a Chromium browser
        if cdp is not None and self.is_browser_process(proc):
            dom = cdp.extract_dom(title_hint=win.get("title"))
            if dom and dom.get("count", 0) > 0:
                state.save_elements_cache({"source": "cdp", "count": dom["count"], "elements": dom["elements"]})
                return {
                    "route": "phase1_cdp",
                    "reason": "cdp_dom_live",
                    "window": win,
                    "url": dom.get("url"),
                    "count": dom["count"],
                    "elements": dom["elements"],
                    "compact": dom["compact"],
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }

        # 2. Check shallow UIA cache
        r = win["rect"]
        key = (int(win["hwnd"]), str(win["title"]), int(r["width"]), int(r["height"]))
        now_ms = time.perf_counter() * 1000.0
        if (
            not force_refresh
            and self._cache_data is not None
            and self._cache_key == key
            and (now_ms - self._cache_ts) < self.ttl_ms
        ):
            out = dict(self._cache_data)
            out["cache_hit"] = True
            out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            return out

        # 3. Fast time-budgeted UIA scan
        try:
            uia_res = uia_helper.collect_elements(
                window_query=str(win["hwnd"]),
                max_depth=7,
                max_elements=self.max_elements,
                timeout=max(0.08, self.uia_timeout_ms / 1000.0),
                include_all=False,
                save_cache=True,
            )
            els = uia_res.get("elements", [])
        except Exception as exc:
            return {
                "route": "phase2_visual",
                "reason": f"uia_error:{type(exc).__name__}",
                "window": win,
                "elements": [],
                "compact": "",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        # Sparse UIA (<3 interactive nodes) usually means custom canvas / game / Slate UI -> Phase 2 Visual
        route = "phase1_uia" if len(els) >= 3 else "phase2_visual"
        payload = {
            "route": route,
            "reason": "uia_rich" if route == "phase1_uia" else f"uia_sparse:{len(els)}",
            "cache_hit": False,
            "window": win,
            "count": len(els),
            "elements": els,
            "compact": format_elements_compact(els),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
        self._cache_key = key
        self._cache_ts = time.perf_counter() * 1000.0
        self._cache_data = payload
        return payload
