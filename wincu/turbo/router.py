"""Dual-System Async Router (System-2 Brain + System-1 Reflex) & Colab QLoRA Trajectory Recorder."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import threading
import time
from typing import Any

from .. import state
from . import action_dsl, dxgi_capture, live_dom_uia, vlm_client


@dataclass
class RouterConfig:
    mode: str = "hybrid"  # "hybrid" (auto Phase 1 + Phase 2), "fast" (Phase 1 only), "visual" (Phase 2 only)
    visual_width: int = 960
    visual_height: int = 540
    jpeg_quality: int = 80
    use_roi_on_dirty: bool = False
    max_reflex_tokens: int = 32
    enable_thinking: bool = False
    system2_interval_sec: float = 2.5
    max_steps: int = 30
    dry_run: bool = False
    record_dir: Path | None = None


class TrajectoryRecorder:
    """Records (frame, compact_state, action_dsl, timings) trajectories ready for colab-cli QLoRA fine-tuning."""

    def __init__(self, out_dir: Path) -> None:
        self.out_dir = Path(out_dir)
        self.frames_dir = self.out_dir / "frames"
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.out_dir / "trajectories.jsonl"
        self._step = 0

    def record(
        self,
        goal: str,
        route: str,
        image_bytes_b64: str | None,
        compact_elements: str,
        raw_model_output: str,
        parsed_ops: list[action_dsl.ActionOp],
        meta: dict[str, Any],
    ) -> None:
        self._step += 1
        frame_rel: str | None = None
        if image_bytes_b64:
            import base64

            frame_name = f"step_{self._step:05d}.jpg"
            (self.frames_dir / frame_name).write_bytes(base64.b64decode(image_bytes_b64))
            frame_rel = f"frames/{frame_name}"

        entry = {
            "step": self._step,
            "ts": time.time(),
            "goal": goal,
            "route": route,
            "frame": frame_rel,
            "elements": compact_elements[:2000],
            "dsl_target": "\n".join(op.raw or op.op for op in parsed_ops),
            "raw_output": raw_model_output,
            "meta": meta,
        }
        with self.jsonl_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


class DualSystemRouter:
    """Coordinates Phase 1 (Zero-Pixel UIA/CDP) + Phase 2 (DXGI Visual) + Async System-2 Planner."""

    def __init__(
        self,
        reflex_client: vlm_client.VLMClient,
        planner_client: vlm_client.VLMClient | None = None,
        config: RouterConfig | None = None,
        cdp_port: int = 9222,
    ) -> None:
        self.reflex = reflex_client
        self.planner = planner_client
        self.config = config or RouterConfig()
        self.stream = dxgi_capture.TurboScreenStream(prefer_dxgi=True)
        self.cdp = live_dom_uia.CDPClient(port=cdp_port)
        self.uia = live_dom_uia.LiveUIACache()
        self.executor = action_dsl.ActionChunkExecutor(stream=self.stream, cdp=self.cdp, uia_cache=self.uia)
        self.recorder = TrajectoryRecorder(self.config.record_dir) if self.config.record_dir else None

        # Shared async System-2 state
        self._s2_lock = threading.Lock()
        self._s2_subgoal: str = ""
        self._s2_stop = threading.Event()
        self._s2_thread: threading.Thread | None = None
        self._latest_state_for_s2: dict[str, Any] = {}

    def _start_system2(self, goal: str) -> None:
        if self.planner is None:
            return
        self._s2_stop.clear()

        def _loop() -> None:
            s2_sys = (
                "You are the high-level System-2 strategic planner for a real-time Windows computer-use agent. "
                "Given the main goal and current desktop snapshot, reply in ONE short imperative sentence (<25 words) "
                "describing the immediate concrete micro-goal for the fast System-1 reflex controller."
            )
            while not self._s2_stop.is_set():
                with self._s2_lock:
                    snap = dict(self._latest_state_for_s2)
                if snap:
                    try:
                        res = self.planner.complete(
                            system_prompt=s2_sys,
                            user_text=f"Goal: {goal}\nWindow: {snap.get('window_title','')}\nElements:\n{snap.get('compact','')[:1200]}",
                            image_b64=snap.get("image_b64"),
                            max_tokens=40,
                            temperature=0.0,
                            enable_thinking=False,
                        )
                        if res.text:
                            with self._s2_lock:
                                self._s2_subgoal = res.text.strip()
                    except Exception:
                        pass
                self._s2_stop.wait(timeout=max(0.5, self.config.system2_interval_sec))

        self._s2_thread = threading.Thread(target=_loop, daemon=True)
        self._s2_thread.start()

    def _stop_system2(self) -> None:
        self._s2_stop.set()
        if self._s2_thread is not None:
            self._s2_thread.join(timeout=1.5)
            self._s2_thread = None

    def step(self, goal: str, history: list[str] | None = None) -> dict[str, Any]:
        """Execute one complete Observe -> Route -> Think/Reflex -> Act cycle with full ms telemetry."""
        t_step = time.perf_counter()
        hist_str = " | ".join((history or [])[-5:])

        # 1. Decide Phase 1 (Zero-Pixel UIA/CDP) vs Phase 2 (Visual DXGI)
        snap = (
            self.uia.get_snapshot(cdp=self.cdp)
            if self.config.mode in ("hybrid", "fast")
            else {"route": "phase2_visual", "reason": "forced_visual", "window": None, "elements": [], "compact": "", "elapsed_ms": 0.0}
        )
        route = snap["route"]
        if self.config.mode == "fast" and route == "phase2_visual":
            route = "phase1_uia"

        with self._s2_lock:
            subgoal = self._s2_subgoal

        active_goal = f"{goal}\nImmediate micro-goal: {subgoal}" if subgoal else goal
        image_b64: str | None = None
        enc_meta: dict[str, Any] = {}
        screen_rect = {"x": 0, "y": 0, "width": 1920, "height": 1080}
        capture_ms = 0.0
        capture_backend = "none"

        # 2. Prepare observation payload
        if route in ("phase1_cdp", "phase1_uia") and snap.get("compact"):
            win = snap.get("window") or {}
            if win.get("rect"):
                screen_rect = win["rect"]
            user_prompt = (
                f"Goal: {active_goal}\n"
                f"Window: {win.get('title', '')} ({win.get('process', '')})\n"
                f"Recent actions: {hist_str or 'none'}\n"
                f"Interactive elements (prefer `I id`):\n{snap['compact']}\n"
                "Output compact action line(s):"
            )
        else:
            route = "phase2_visual"
            pkt = self.stream.grab(timeout_ms=16)
            capture_ms = pkt.capture_ms
            capture_backend = pkt.backend
            roi = pkt.merged_dirty_roi() if (self.config.use_roi_on_dirty and pkt.dirty_rects) else None
            pil_img, screen_rect = pkt.crop_image(roi)
            image_b64, enc_meta = dxgi_capture.encode_image_b64(
                pil_img,
                target_width=self.config.visual_width,
                target_height=self.config.visual_height if roi is None else None,
                jpeg_quality=self.config.jpeg_quality,
            )
            win = snap.get("window") or {}
            user_prompt = (
                f"Goal: {active_goal}\n"
                f"Window: {win.get('title', '')} ({win.get('process', '')})\n"
                f"Recent actions: {hist_str or 'none'}\n"
                "Output compact action line(s):"
            )

        # Feed async System-2 planner without blocking
        if self.planner is not None:
            with self._s2_lock:
                self._latest_state_for_s2 = {
                    "window_title": (snap.get("window") or {}).get("title", ""),
                    "compact": snap.get("compact", ""),
                    "image_b64": image_b64,
                }

        # 3. Call System-1 Reflex model
        inf = self.reflex.complete(
            system_prompt=action_dsl.DSL_SYSTEM_PROMPT,
            user_text=user_prompt,
            image_b64=image_b64,
            max_tokens=self.config.max_reflex_tokens,
            temperature=0.0,
            enable_thinking=self.config.enable_thinking,
        )

        # 4. Parse & Execute Action Chunk
        ops = action_dsl.parse_actions(inf.text, coord_mode="norm1000")
        exec_res = self.executor.execute_chunk(
            ops=ops,
            screen_rect=screen_rect,
            elements=snap.get("elements"),
            dry_run=self.config.dry_run,
        )

        total_ms = round((time.perf_counter() - t_step) * 1000.0, 2)
        telemetry = {
            "route": route,
            "route_reason": snap.get("reason"),
            "observe_uia_ms": snap.get("elapsed_ms", 0.0),
            "capture_backend": capture_backend,
            "capture_ms": capture_ms,
            "encode_ms": enc_meta.get("encode_ms", 0.0),
            "vlm_wall_ms": inf.wall_ms,
            "vlm_prefill_ms": inf.prompt_ms,
            "vlm_decode_ms": inf.predicted_ms,
            "prompt_tokens": inf.prompt_tokens,
            "predicted_tokens": inf.predicted_tokens,
            "exec_ms": exec_res["total_ms"],
            "step_total_ms": total_ms,
        }

        if self.recorder is not None:
            self.recorder.record(
                goal=goal,
                route=route,
                image_bytes_b64=image_b64,
                compact_elements=snap.get("compact", ""),
                raw_model_output=inf.text,
                parsed_ops=ops,
                meta=telemetry,
            )

        return {
            "ok": True,
            "done": exec_res["done"],
            "raw_output": inf.text,
            "ops": [op.raw or op.op for op in ops],
            "exec": exec_res,
            "telemetry": telemetry,
        }

    def run(self, goal: str) -> list[dict[str, Any]]:
        """Run full Dual-System closed loop until DONE, max_steps, or failsafe stop."""
        history: list[str] = []
        trace: list[dict[str, Any]] = []
        self._start_system2(goal)
        try:
            for _ in range(self.config.max_steps):
                if state.is_stopped():
                    break
                res = self.step(goal, history=history)
                trace.append(res)
                history.extend(res["ops"][:3])
                if res["done"]:
                    break
        finally:
            self._stop_system2()
        return trace

    def close(self) -> None:
        self._stop_system2()
        self.executor.close()
        self.cdp.close()
        self.stream.close()
