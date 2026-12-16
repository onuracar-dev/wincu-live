"""Unit and smoke tests for win-cu (safe to run even on isolated desktop)."""

from __future__ import annotations

import ctypes
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from wincu import cli, input_ctrl, state, vision, win32_core


class TestWinCU(unittest.TestCase):
    def test_dpi_mode_is_per_monitor_v2(self) -> None:
        mode = win32_core.enable_dpi_awareness()
        self.assertEqual(mode, "per_monitor_v2")

    def test_win32_input_struct_size_64bit(self) -> None:
        expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(win32_core.INPUT), expected)

    def test_hotkey_parsing(self) -> None:
        self.assertEqual(input_ctrl.parse_hotkey_args(["ctrl+shift+s"]), ["ctrl", "shift", "s"])
        self.assertEqual(input_ctrl.parse_hotkey_args(["control", "return"]), ["ctrl", "enter"])
        self.assertEqual(input_ctrl.parse_hotkey_args(["cmd+alt+del"]), ["win", "alt", "delete"])

    def test_grid_and_annotation_rendering(self) -> None:
        img = Image.new("RGB", (1280, 720), (32, 36, 44))
        elements = [
            {"id": 1, "type": "Button", "name": "Build Lighting", "rect": {"x": 200, "y": 140, "width": 180, "height": 42}, "center": [290, 161]},
            {"id": 2, "type": "Edit", "name": "Search", "rect": {"x": 500, "y": 140, "width": 320, "height": 38}, "center": [660, 159]},
        ]
        out = vision._draw_annotations(img, elements, 0, 0, 1920, 1080)
        out = vision._draw_grid(out, 0, 0, 1920, 1080, step=100)
        out = vision._draw_cursor(out, 960, 540, 0, 0, 1920, 1080)
        self.assertEqual(out.size, (1280, 720))

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "rendered.png"
            out.save(p)
            self.assertTrue(p.exists() and p.stat().st_size > 1000)

    def test_stop_resume_state(self) -> None:
        was_stopped = state.is_stopped()
        try:
            state.set_stopped("unit-test")
            self.assertTrue(state.is_stopped())
            state.clear_stopped()
            self.assertFalse(state.is_stopped())
        finally:
            if was_stopped:
                state.set_stopped("restored")
            else:
                state.clear_stopped()

    def test_cli_parser_commands(self) -> None:
        parser = cli.build_parser()
        args = parser.parse_args(["screenshot", "--grid", "100", "--annotate", "--cursor", "--max-width", "1400"])
        self.assertEqual(args.command, "screenshot")
        self.assertEqual(args.grid, 100)
        self.assertTrue(args.annotate)
        self.assertTrue(args.cursor)
        self.assertEqual(args.max_width, 1400)

        args_drag = parser.parse_args(["drag", "100", "200", "300", "400", "--button", "middle", "--mod", "shift"])
        self.assertEqual(args_drag.button, "middle")
        self.assertEqual(args_drag.mod, ["shift"])

    def test_mcp_server_registers_6_thin_tools(self) -> None:
        import asyncio
        import mcp_server

        tools = asyncio.run(mcp_server.mcp.list_tools())
        names = [t.name for t in tools]
        self.assertEqual(names, ["screenshot", "windows", "ui_inspect", "mouse", "keyboard", "control"])


if __name__ == "__main__":
    unittest.main()
