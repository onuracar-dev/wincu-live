#!/usr/bin/env python3
"""RX 6700 XT Profiling Benchmark for Holo-3.1-4B: Prefill vs Decode ms, Resolution Sweet-Spot & Grounding Accuracy."""

from __future__ import annotations

import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from wincu.turbo import action_dsl, dxgi_capture, vlm_client

ROOT = Path(__file__).resolve().parent
SERVER_EXE = ROOT / "runtime" / "llama-vulkan" / "llama-server.exe"
MODEL_PATH = ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.Q4_K_M.gguf"
MMPROJ_PATH = ROOT / "models" / "Holo-3.1-4B" / "Holo-3.1-4B.mmproj-Q8_0.gguf"


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("segoeui.ttf", "arialbd.ttf", "arial.ttf", "consola.ttf"):
        try:
            return ImageFont.truetype(name, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def build_desktop_editor_scene() -> tuple[Image.Image, dict[str, tuple[int, int, int, int]]]:
    """Build a crisp 1920x1080 Unreal/IDE-like dark desktop scene with known ground-truth UI boxes."""
    w, h = 1920, 1080
    img = Image.new("RGB", (w, h), (24, 26, 32))
    d = ImageDraw.Draw(img)
    f_md = _font(22)
    f_sm = _font(18)
    f_lg = _font(28)

    # Top menu bar
    d.rectangle([0, 0, w, 46], fill=(34, 38, 46))
    for i, label in enumerate(["File", "Edit", "Window", "Tools", "Build", "Help"]):
        d.text((20 + i * 95, 11), label, fill=(225, 230, 238), font=f_sm)

    # Toolbar row
    d.rectangle([0, 46, w, 112], fill=(40, 44, 54))
    gt: dict[str, tuple[int, int, int, int]] = {}

    buttons = [
        ("Save All", (24, 58, 174, 102), (55, 65, 82)),
        ("Build Lighting", (196, 58, 406, 102), (48, 110, 185)),
        ("Play", (428, 58, 548, 102), (42, 155, 88)),
        ("Export FBX", (570, 58, 750, 102), (186, 104, 32)),
        ("Settings", (1730, 58, 1890, 102), (70, 76, 90)),
    ]
    for label, box, color in buttons:
        d.rounded_rectangle(box, radius=8, fill=color, outline=(180, 190, 210), width=2)
        bb = d.textbbox((0, 0), label, font=f_md)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        cx = (box[0] + box[2]) // 2
        cy = (box[1] + box[3]) // 2
        d.text((cx - tw // 2, cy - th // 2 - 2), label, fill=(255, 255, 255), font=f_md)
        gt[label] = box

    # Left hierarchy panel
    d.rectangle([0, 112, 340, h], fill=(30, 33, 40))
    d.text((20, 130), "Scene Outliner", fill=(170, 180, 195), font=f_md)
    for idx, item in enumerate(["MainCamera", "DirectionalLight", "PlayerCharacter", "TerrainMesh", "EnemySpawner"]):
        y0 = 175 + idx * 46
        box = (16, y0, 324, y0 + 38)
        d.rectangle(box, fill=(44, 49, 60))
        d.text((28, y0 + 8), item, fill=(230, 235, 245), font=f_sm)
        gt[item] = box

    # Center 3D viewport + right inspector
    d.rectangle([340, 112, 1520, h], fill=(18, 22, 28))
    d.text((830, 510), "3D Viewport (Lit)", fill=(95, 110, 130), font=f_lg)

    d.rectangle([1520, 112, w, h], fill=(30, 33, 40))
    d.text((1544, 130), "Details Inspector", fill=(170, 180, 195), font=f_md)
    compile_box = (1550, 960, 1890, 1024)
    d.rounded_rectangle(compile_box, radius=8, fill=(205, 58, 66), outline=(255, 180, 180), width=2)
    d.text((1635, 978), "Compile Shaders", fill=(255, 255, 255), font=f_md)
    gt["Compile Shaders"] = compile_box

    return img, gt


def build_game_hud_scene() -> tuple[Image.Image, dict[str, tuple[int, int, int, int]]]:
    """Build a crisp 1920x1080 sandbox game HUD scene with known ground-truth targets."""
    w, h = 1920, 1080
    img = Image.new("RGB", (w, h), (38, 66, 44))
    d = ImageDraw.Draw(img)
    f_md = _font(22)
    f_sm = _font(18)

    gt: dict[str, tuple[int, int, int, int]] = {}
    # Ground + sky horizon
    d.rectangle([0, 0, w, 460], fill=(74, 128, 184))
    # Target enemy box in viewport
    enemy_box = (1180, 420, 1360, 620)
    d.rectangle(enemy_box, fill=(175, 45, 45), outline=(255, 220, 90), width=3)
    d.rectangle([1190, 392, 1350, 412], fill=(220, 35, 35))
    d.text((1205, 362), "Goblin Lv.4", fill=(255, 245, 190), font=f_md)
    gt["Goblin Lv.4"] = enemy_box

    # Bottom crafting / hotbar panel
    d.rectangle([520, 940, 1400, 1055], fill=(26, 28, 34), outline=(140, 145, 160), width=2)
    slots = ["1: Sword", "2: Pickaxe", "3: Torch", "4: Wood", "5: Apple"]
    for i, label in enumerate(slots):
        x0 = 540 + i * 168
        box = (x0, 956, x0 + 152, 1038)
        d.rounded_rectangle(box, radius=6, fill=(52, 56, 68), outline=(180, 185, 200), width=2)
        d.text((x0 + 16, 984), label, fill=(245, 245, 245), font=f_sm)
        gt[label] = box

    return img, gt


def evaluate_grounding(
    raw_output: str,
    screen_rect: dict[str, int],
    gt_box: tuple[int, int, int, int],
    coord_mode: str = "norm1000",
) -> dict[str, Any]:
    ops = action_dsl.parse_actions(raw_output, coord_mode=coord_mode)
    click_op = next((o for o in ops if o.op in ("L", "R", "D", "MID")), None)
    if click_op is None:
        return {"parsed": False, "hit": False, "error_px": None, "pred_xy": None}

    px, py = action_dsl.map_coords_to_screen(click_op.args["x"], click_op.args["y"], screen_rect, click_op.coord_mode)
    x1, y1, x2, y2 = gt_box
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    err = math.hypot(px - cx, py - cy)
    hit = (x1 <= px <= x2) and (y1 <= py <= y2)
    return {"parsed": True, "hit": hit, "error_px": round(err, 1), "pred_xy": [px, py], "gt_center": [int(cx), int(cy)]}


def run_benchmark(
    port: int = 8081,
    use_running_server: bool = False,
    repeat: int = 2,
    model_path: Path | None = None,
    mmproj_path: Path | None = None,
    tag: str = "holo-3.1-4b",
) -> int:
    mgr: vlm_client.LlamaServerManager | None = None
    base_url = f"http://127.0.0.1:{port}/v1"
    m_path = Path(model_path) if model_path else MODEL_PATH
    mm_path = Path(mmproj_path) if mmproj_path else MMPROJ_PATH

    if not use_running_server:
        print(f"Launching llama-server Vulkan on RX 6700 XT ({tag}, port {port})...", flush=True)
        mgr = vlm_client.LlamaServerManager(
            server_exe=SERVER_EXE,
            model_path=m_path,
            mmproj_path=mm_path,
            port=port,
            ctx_size=4096,
            gpu_layers=99,
            flash_attn="on",
        )
        mgr.start(wait_timeout=120.0, log_path=ROOT / ".cu_state" / f"bench_{tag}_server.log")
        print(f"llama-server Vulkan READY ({tag}).", flush=True)

    client = vlm_client.VLMClient(base_url=base_url, model=tag)
    try:
        desktop_img, desktop_gt = build_desktop_editor_scene()
        game_img, game_gt = build_game_hud_scene()

        # Warmup call so Vulkan pipelines / shaders / KV buffers are hot
        warm_b64, _ = dxgi_capture.encode_image_b64(desktop_img, target_width=640, target_height=360, jpeg_quality=80)
        _ = client.complete(
            system_prompt=action_dsl.DSL_SYSTEM_PROMPT,
            user_text="Click the 'Play' button.",
            image_b64=warm_b64,
            max_tokens=16,
            enable_thinking=False,
        )

        # ROI crop around top toolbar (simulating DXGI DirtyRect / active region crop)
        roi_box = dxgi_capture.RectBox(0, 0, 820, 260)
        roi_img = desktop_img.crop((roi_box.x, roi_box.y, roi_box.x + roi_box.width, roi_box.y + roi_box.height))
        roi_rect = roi_box.as_dict()

        json_sys = (
            'You are a Windows GUI agent. Return ONLY JSON: {"action":"click","x":<0..999>,"y":<0..999>} '
            "with normalized 0..999 coordinates."
        )
        uia_compact = (
            '[1] Button "Save All" (99,80)\n'
            '[2] Button "Build Lighting" (301,80)\n'
            '[3] Button "Play" (488,80)\n'
            '[4] Button "Export FBX" (660,80)\n'
            '[5] Button "Settings" (1810,80)\n'
            '[6] Button "Compile Shaders" (1720,992)'
        )

        cases: list[dict[str, Any]] = [
            {
                "name": "1. Stock Thinking ON + JSON (1280x720)",
                "img": desktop_img,
                "size": (1280, 720),
                "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080},
                "sys": json_sys,
                "prompt": "Click the 'Export FBX' button.",
                "gt": desktop_gt["Export FBX"],
                "think": True,
                "max_tokens": 256,
            },
            {
                "name": "2. No-Think + JSON (1280x720)",
                "img": desktop_img,
                "size": (1280, 720),
                "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080},
                "sys": json_sys,
                "prompt": "Click the 'Export FBX' button.",
                "gt": desktop_gt["Export FBX"],
                "think": False,
                "max_tokens": 40,
            },
            {
                "name": "3. No-Think + 4-Token DSL (1280x720)",
                "img": desktop_img,
                "size": (1280, 720),
                "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080},
                "sys": action_dsl.DSL_SYSTEM_PROMPT,
                "prompt": "Click the 'Export FBX' button. Output ONLY one line like: L x y",
                "gt": desktop_gt["Export FBX"],
                "think": False,
                "max_tokens": 16,
            },
            {
                "name": "4. No-Think + 4-Token DSL (960x540)",
                "img": desktop_img,
                "size": (960, 540),
                "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080},
                "sys": action_dsl.DSL_SYSTEM_PROMPT,
                "prompt": "Click the 'Compile Shaders' button. Output ONLY one line like: L x y",
                "gt": desktop_gt["Compile Shaders"],
                "think": False,
                "max_tokens": 16,
            },
            {
                "name": "5. No-Think + 4-Token DSL (640x360)",
                "img": desktop_img,
                "size": (640, 360),
                "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080},
                "sys": action_dsl.DSL_SYSTEM_PROMPT,
                "prompt": "Click the 'Build Lighting' button. Output ONLY one line like: L x y",
                "gt": desktop_gt["Build Lighting"],
                "think": False,
                "max_tokens": 16,
            },
            {
                "name": "6. Game HUD 4-Token DSL (640x360)",
                "img": game_img,
                "size": (640, 360),
                "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080},
                "sys": action_dsl.DSL_SYSTEM_PROMPT,
                "prompt": "Click the red enemy 'Goblin Lv.4'. Output ONLY one line like: L x y",
                "gt": game_gt["Goblin Lv.4"],
                "think": False,
                "max_tokens": 16,
            },
            {
                "name": "7. DXGI ROI Crop 512x162 + DSL",
                "img": roi_img,
                "size": (512, 162),
                "rect": roi_rect,
                "sys": action_dsl.DSL_SYSTEM_PROMPT,
                "prompt": "Click the 'Export FBX' button. Output ONLY one line like: L x y",
                "gt": desktop_gt["Export FBX"],
                "think": False,
                "max_tokens": 16,
            },
            {
                "name": "8. Phase-1 Zero-Pixel UIA/DOM Text-Only",
                "img": None,
                "size": None,
                "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080},
                "sys": action_dsl.DSL_SYSTEM_PROMPT,
                "prompt": f"Goal: Click 'Compile Shaders'.\nElements:\n{uia_compact}\nOutput ONLY: I id",
                "gt": None,
                "expected_id": 6,
                "think": False,
                "max_tokens": 12,
            },
        ]

        summary: list[dict[str, Any]] = []
        print("\n" + "=" * 112)
        print(f"{'CASE':<40} {'ENC':>5} {'PREFILL':>8} {'DECODE':>7} {'WALL':>8} {'P_TOK':>6} {'D_TOK':>5} {'D_TPS':>6} {'HIT / ERR':>14}")
        print("-" * 112)

        for c in cases:
            runs: list[vlm_client.InferenceResult] = []
            for rep_i in range(max(1, repeat)):
                # Mutate 1 bottom-right pixel on visual repeats so each run measures a true NEW screen frame (no fake 100% image cache hit)
                if c["img"] is not None:
                    tw, th = c["size"]
                    frame_i = c["img"].copy()
                    frame_i.putpixel((frame_i.width - 1, frame_i.height - 1), (rep_i * 37 % 255, (rep_i * 73) % 255, 128))
                    b64, em = dxgi_capture.encode_image_b64(frame_i, target_width=tw, target_height=th, jpeg_quality=80)
                    enc_ms = em["encode_ms"]
                    prompt_i = c["prompt"]
                else:
                    prompt_i = f"{c['prompt']} [tick={rep_i}]"
                res = client.complete(
                    system_prompt=c["sys"],
                    user_text=prompt_i,
                    image_b64=b64,
                    max_tokens=c["max_tokens"],
                    temperature=0.0,
                    enable_thinking=c["think"],
                )
                runs.append(res)

            # Use median across repeats
            wall_med = round(statistics.median(r.wall_ms for r in runs), 1)
            prefill_vals = [r.prompt_ms for r in runs if r.prompt_ms is not None]
            decode_vals = [r.predicted_ms for r in runs if r.predicted_ms is not None]
            prefill_med = round(statistics.median(prefill_vals), 1) if prefill_vals else -1.0
            decode_med = round(statistics.median(decode_vals), 1) if decode_vals else -1.0
            last = runs[-1]

            if c["gt"] is not None:
                g = evaluate_grounding(last.text, c["rect"], c["gt"], coord_mode="norm1000")
                hit_str = f"{'HIT' if g['hit'] else 'MISS'} ({g['error_px']}px)" if g["parsed"] else "PARSE_FAIL"
            else:
                ops = action_dsl.parse_actions(last.text)
                hit_ok = any(o.op == "I" and o.args.get("id") == c.get("expected_id") for o in ops)
                g = {"parsed": len(ops) > 0, "hit": hit_ok, "error_px": 0.0 if hit_ok else None}
                hit_str = "HIT (ID=6)" if hit_ok else f"MISS ({last.text[:14]})"

            print(
                f"{c['name']:<40} {enc_ms:>5.1f} {prefill_med:>8.1f} {decode_med:>7.1f} {wall_med:>8.1f} "
                f"{str(last.prompt_tokens or '-'):>6} {str(last.predicted_tokens or '-'):>5} "
                f"{str(last.decode_tps or '-'):>6} {hit_str:>14}",
                flush=True,
            )

            summary.append(
                {
                    "name": c["name"],
                    "size": list(c["size"]) if c["size"] else None,
                    "think": c["think"],
                    "encode_ms": enc_ms,
                    "prefill_ms": prefill_med,
                    "decode_ms": decode_med,
                    "wall_ms": wall_med,
                    "prompt_tokens": last.prompt_tokens,
                    "predicted_tokens": last.predicted_tokens,
                    "cache_tokens": last.cache_tokens,
                    "prompt_tps": last.prompt_tps,
                    "decode_tps": last.decode_tps,
                    "grounding": g,
                    "raw_output": last.text,
                    "reasoning_len": len(last.reasoning_content or ""),
                }
            )

        print("=" * 112)
        out_path = ROOT / ".cu_state" / f"bench_{tag}_results.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Saved full baseline JSON to: {out_path}", flush=True)
        return 0
    finally:
        client.close()
        if mgr is not None:
            mgr.stop()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--running", action="store_true")
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--model", type=str, default=None)
    ap.add_argument("--mmproj", type=str, default=None)
    ap.add_argument("--tag", type=str, default="holo-3.1-4b")
    a = ap.parse_args()
    raise SystemExit(
        run_benchmark(
            port=a.port,
            use_running_server=a.running,
            repeat=a.repeat,
            model_path=Path(a.model) if a.model else None,
            mmproj_path=Path(a.mmproj) if a.mmproj else None,
            tag=a.tag,
        )
    )
