"""Unit tests for wincu-turbo subsystems (DXGI diff, Action DSL, Chunk Executor, fast_input, router)."""

from __future__ import annotations

import unittest
import numpy as np
from PIL import Image

from wincu.turbo import action_dsl, dxgi_capture, fast_input, live_dom_uia


class TestWinCUTurbo(unittest.TestCase):
    def test_vectorized_dirty_rect_diff(self) -> None:
        a = np.zeros((1080, 1920, 3), dtype=np.uint8)
        b = a.copy()
        # No change
        rects0, px0 = dxgi_capture.compute_fast_dirty_rects(a, b)
        self.assertEqual(rects0, [])
        self.assertEqual(px0, 0)

        # Draw a small UI popup change around (400..520, 200..280)
        b[200:280, 400:520, :] = 220
        rects1, px1 = dxgi_capture.compute_fast_dirty_rects(a, b)
        self.assertGreater(len(rects1), 0)
        self.assertGreater(px1, 5000)

        pkt = dxgi_capture.FramePacket(rgb=b, origin_x=0, origin_y=0, width=1920, height=1080, dirty_rects=rects1)
        roi = pkt.merged_dirty_roi(pad=32, min_size=384)
        self.assertIsNotNone(roi)
        assert roi is not None
        self.assertGreaterEqual(roi.width, 384)
        self.assertGreaterEqual(roi.height, 384)
        # Ensure changed region lies inside merged ROI
        self.assertLessEqual(roi.x, 400)
        self.assertLessEqual(roi.y, 200)
        self.assertGreaterEqual(roi.x + roi.width, 520)
        self.assertGreaterEqual(roi.y + roi.height, 280)

    def test_encode_image_b64_in_memory(self) -> None:
        img = Image.new("RGB", (1920, 1080), (24, 30, 40))
        b64, meta = dxgi_capture.encode_image_b64(img, target_width=640, target_height=360, jpeg_quality=80)
        self.assertTrue(len(b64) > 200)
        self.assertEqual(meta["encoded_size"], [640, 360])
        self.assertLess(meta["encode_ms"], 100.0)

    def test_action_dsl_compact_and_json_parsing(self) -> None:
        dsl = """
        <think>hidden reasoning</think>
        L 500 250
        W 300
        TE merhaba dünya
        M +120 -30 4
        H w 250
        K ctrl+shift+s
        I 7
        DONE
        """
        ops = action_dsl.parse_actions(dsl)
        self.assertEqual([o.op for o in ops], ["L", "W", "TE", "M", "H", "K", "I", "DONE"])
        self.assertEqual(ops[0].args["x"], 500.0)
        self.assertEqual(ops[2].args["text"], "merhaba dünya")
        self.assertEqual(ops[3].args["dx"], 120)
        self.assertEqual(ops[3].args["dy"], -30)
        self.assertEqual(ops[4].args, {"key": "w", "ms": 250})
        self.assertEqual(ops[6].args["id"], 7)

        # Semicolon single-line chunk
        ops_semi = action_dsl.parse_actions("L 100 200; W 200; P enter")
        self.assertEqual([o.op for o in ops_semi], ["L", "W", "P"])

        # JSON tool-call compatibility
        j = '{"name": "click", "arguments": {"x": 750, "y": 500, "button": "right"}}'
        ops_j = action_dsl.parse_actions(j)
        self.assertEqual(len(ops_j), 1)
        self.assertEqual(ops_j[0].op, "R")

        ops_open = action_dsl.parse_actions('{"action": "open_app", "name": "chrome"}')
        self.assertEqual(len(ops_open), 1)
        self.assertEqual(ops_open[0].op, "OPEN")
        self.assertEqual(ops_open[0].args["name"], "chrome")

        plan_json = (
            '[{"action":"close_window","target":"Steam","force":true},'
            '{"action":"press","key":"right","count":4},'
            '{"action":"press","key":"ctrl+z"},'
            '{"action":"move","x":450,"y":500},'
            '{"action":"open_url","url":"https://music.youtube.com"},'
            '{"action":"wait_window","target":"Visual Studio Code","timeout_sec":10},'
            '{"action":"draw_strokes","strokes":[[[300,500],[700,500]],[[450,350],[550,650]]]},'
            '{"action":"quit_self"}]'
        )
        ops_plan = action_dsl.parse_actions(plan_json)
        self.assertEqual([o.op for o in ops_plan], ["CLOSE_WIN", "P", "K", "MOVE", "URL", "WAIT_WIN", "DRAW", "QUIT_SELF"])
        self.assertTrue(ops_plan[0].args["force"])
        self.assertEqual(ops_plan[1].args, {"key": "right", "count": 4})
        self.assertEqual(ops_plan[2].args, {"combo": "ctrl+z"})
        self.assertEqual(ops_plan[3].args, {"x": 450.0, "y": 500.0})
        self.assertEqual(len(ops_plan[6].args["strokes"]), 2)
        self.assertEqual(fast_input.resolve_vk("media_play_pause"), 0xB3)
        self.assertEqual(fast_input.resolve_vk("numpad_plus"), 0x6B)
        self.assertEqual(fast_input.resolve_vk("numpad_minus"), 0x6D)
        self.assertEqual(fast_input.resolve_vk("numpad_0"), 0x60)
        self.assertEqual(fast_input.resolve_vk("numpad_enter"), 0x0D)

    def test_gemini_live_config_and_tools_schema(self) -> None:
        from google.genai import types
        from wincu.turbo import gemini_live

        env_p = gemini_live.ensure_gemini_env_template()
        self.assertTrue(env_p.exists())
        decls = gemini_live._build_tool_declarations()
        cfg = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=types.Content(parts=[types.Part(text=gemini_live.GEMINI_LIVE_SYSTEM_PROMPT)]),
            tools=decls,
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
        )
        self.assertEqual(cfg.response_modalities, ["AUDIO"])
        fn_map = {f["name"]: f for f in decls[0]["function_declarations"]}
        self.assertGreaterEqual(len(fn_map), 20)
        self.assertIn("run_task", fn_map)
        self.assertIn("smart_click", fn_map)
        self.assertIn("ask_expert", fn_map)
        self.assertIn("move_mouse", fn_map)
        self.assertIn("force", fn_map["close_window"]["parameters"]["properties"])

        # Verify default 2.0 FPS, sniper URL setter, and cancel_active_task
        eng = gemini_live.GeminiLiveEngine(api_key="dummy-key")
        self.assertEqual(eng.video_fps, 2.0)
        eng.set_sniper_url("http://127.0.0.1:8081/v1/")
        self.assertEqual(eng._sniper_url, "http://127.0.0.1:8081/v1")
        eng.cancel_active_task()
        self.assertTrue(eng._task_cancel.is_set())

    def test_uia_sniper_matcher_precision_and_pill_guard(self) -> None:
        from wincu.turbo import gemini_live

        elems = [
            {"id": 1, "type": "Button", "name": "Save", "rect": {"x": 800, "y": 500, "width": 90, "height": 28}, "center": [845, 514]},
            {"id": 2, "type": "Button", "name": "Don't Save", "rect": {"x": 910, "y": 500, "width": 110, "height": 28}, "center": [965, 514]},
            {"id": 3, "type": "Button", "name": "Cancel", "rect": {"x": 1040, "y": 500, "width": 90, "height": 28}, "center": [1085, 514]},
        ]
        hit = gemini_live._match_uia_element(elems, "Don't Save button")
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit["id"], 2)

        # Ensure pill guard blocks elements under pill AND never falls back to opposite 'Save' button
        blocked = gemini_live._match_uia_element(elems, "Don't Save", is_inside_pill=lambda x, y: x == 965 and y == 514)
        self.assertIsNone(blocked)
        self.assertIsNone(gemini_live._match_uia_element(elems, "NonExistentButton"))

    def test_opencode_planner_json_parser(self) -> None:
        from wincu.turbo import opencode_planner

        raw = '```json\n[{"action":"close_window","target":"Steam"},{"action":"open_url","url":"https://music.youtube.com"}]\n```'
        steps = opencode_planner.parse_plan_json(raw)
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0]["action"], "close_window")
        self.assertEqual(steps[1]["url"], "https://music.youtube.com")

        adv_obj = opencode_planner._parse_json_object('{"diagnosis":"Blender dialog open","steps":["smart_click(\'Cancel\')","press_key(\'x\')"],"warnings":""}')
        self.assertIsNotNone(adv_obj)
        assert adv_obj is not None
        self.assertEqual(len(adv_obj["steps"]), 2)

    def test_coord_mapping_and_dry_run_chunk(self) -> None:
        rect = {"x": 100, "y": 50, "width": 1000, "height": 500}
        sx, sy = action_dsl.map_coords_to_screen(500, 500, rect, "norm1000")
        self.assertAlmostEqual(sx, 600, delta=1)
        self.assertAlmostEqual(sy, 300, delta=1)

        exe = action_dsl.ActionChunkExecutor()
        ops = action_dsl.parse_actions("L 500 500\nW 100\nDONE")
        res = exe.execute_chunk(ops, screen_rect=rect, dry_run=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["done"])
        self.assertEqual(res["executed"], 3)
        exe.close()

    def test_fast_input_vk_resolution_and_process_classifier(self) -> None:
        self.assertEqual(fast_input.resolve_vk("w"), ord("W"))
        self.assertEqual(fast_input.resolve_vk("space"), 0x20)
        self.assertEqual(fast_input.resolve_vk("return"), 0x0D)
        self.assertTrue(live_dom_uia.LiveUIACache.is_visual_only_process("UnrealEditor.exe"))
        self.assertTrue(live_dom_uia.LiveUIACache.is_visual_only_process("javaw.exe"))
        self.assertTrue(live_dom_uia.LiveUIACache.is_browser_process("chrome.exe"))

    def test_voice_and_skydive_ui_modules_import_cleanly(self) -> None:
        from wincu.turbo import global_hook, skydive_ui, voice_engine

        ve = voice_engine.LocalVoiceEngine(whisper_model="tiny")
        self.assertFalse(ve.is_recording)
        self.assertFalse(ve.is_hands_free)
        ve.close()

        mon = global_hook.SkydiveSafetyMonitor()
        mon.notify_agent_cursor(500, 500)
        self.assertEqual(mon._expected_cursor, (500, 500))

        self.assertIn("0.8B", skydive_ui.MODEL_PRESETS)
        self.assertIn("4B", skydive_ui.MODEL_PRESETS)


if __name__ == "__main__":
    unittest.main()
