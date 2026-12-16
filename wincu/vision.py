"""DPI-aware screenshot capture with coordinate grid (Unreal/Blender) and Set-of-Mark UIA annotations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import mss
from PIL import Image, ImageDraw, ImageFont

from . import state, uia_helper, win32_core

ANNOTATION_COLORS = [
    (230, 57, 70),    # red
    (29, 132, 181),   # blue
    (42, 157, 143),   # teal
    (233, 138, 21),   # orange
    (131, 56, 236),   # purple
    (0, 150, 100),    # green
]


def _load_font(size: int) -> ImageFont.ImageFont:
    for candidate in ("consola.ttf", "arialbd.ttf", "arial.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(candidate, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def _parse_region(region_str: str) -> dict[str, int]:
    parts = [int(p.strip()) for p in region_str.split(",")]
    if len(parts) != 4:
        raise ValueError("Region must be 'x,y,width,height'")
    x, y, w, h = parts
    if w <= 0 or h <= 0:
        raise ValueError("Region width and height must be positive")
    return {"x": x, "y": y, "width": w, "height": h}


def _draw_grid(
    img: Image.Image,
    origin_x: int,
    origin_y: int,
    orig_w: int,
    orig_h: int,
    step: int,
) -> Image.Image:
    """Draw translucent coordinate grid labeled in TRUE absolute screen pixels."""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = base.size
    sx = w / float(orig_w)
    sy = h / float(orig_h)

    font = _load_font(12)
    step = max(40, int(step))

    # Align grid lines to clean multiples of `step` in absolute screen coordinates
    start_x = ((origin_x + step - 1) // step) * step
    start_y = ((origin_y + step - 1) // step) * step

    # Vertical lines + top labels
    gx = start_x
    while gx < origin_x + orig_w:
        px = int(round((gx - origin_x) * sx))
        is_major = (gx % (step * 2) == 0)
        line_color = (255, 220, 40, 115) if is_major else (255, 255, 255, 55)
        draw.line([(px, 0), (px, h)], fill=line_color, width=1)
        label = str(gx)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.rectangle([px + 2, 2, px + tw + 6, th + 6], fill=(0, 0, 0, 185))
        draw.text((px + 4, 3), label, fill=(255, 230, 80, 255), font=font)
        gx += step

    # Horizontal lines + left labels
    gy = start_y
    while gy < origin_y + orig_h:
        py = int(round((gy - origin_y) * sy))
        is_major = (gy % (step * 2) == 0)
        line_color = (255, 220, 40, 115) if is_major else (255, 255, 255, 55)
        draw.line([(0, py), (w, py)], fill=line_color, width=1)
        label = str(gy)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.rectangle([2, py + 2, tw + 8, py + th + 6], fill=(0, 0, 0, 185))
        draw.text((4, py + 3), label, fill=(255, 230, 80, 255), font=font)
        gy += step

    # Subtle interior coordinate tags at major intersections
    major_step = step * 2
    gx = ((origin_x + major_step - 1) // major_step) * major_step
    while gx < origin_x + orig_w - 40:
        gy = ((origin_y + major_step - 1) // major_step) * major_step
        while gy < origin_y + orig_h - 20:
            px = int(round((gx - origin_x) * sx))
            py = int(round((gy - origin_y) * sy))
            if px > 50 and py > 30:
                tag = f"{gx},{gy}"
                bbox = draw.textbbox((0, 0), tag, font=font)
                tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
                draw.rectangle([px + 2, py + 2, px + tw + 6, py + th + 4], fill=(0, 0, 0, 130))
                draw.text((px + 4, py + 2), tag, fill=(255, 240, 150, 220), font=font)
            gy += major_step
        gx += major_step

    return Image.alpha_composite(base, overlay).convert("RGB")


def _draw_annotations(
    img: Image.Image,
    elements: list[dict[str, Any]],
    origin_x: int,
    origin_y: int,
    orig_w: int,
    orig_h: int,
) -> Image.Image:
    """Draw numbered Set-of-Mark bounding boxes for UIA elements."""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = base.size
    sx = w / float(orig_w)
    sy = h / float(orig_h)
    font = _load_font(12)

    for el in elements:
        r = el["rect"]
        x1 = int(round((r["x"] - origin_x) * sx))
        y1 = int(round((r["y"] - origin_y) * sy))
        x2 = int(round((r["x"] + r["width"] - origin_x) * sx))
        y2 = int(round((r["y"] + r["height"] - origin_y) * sy))
        if x2 < 0 or y2 < 0 or x1 >= w or y1 >= h:
            continue
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w - 1, x2), min(h - 1, y2)

        rgb = ANNOTATION_COLORS[(el["id"] - 1) % len(ANNOTATION_COLORS)]
        draw.rectangle([x1, y1, x2, y2], outline=(*rgb, 235), width=2)

        tag = str(el["id"])
        bbox = draw.textbbox((0, 0), tag, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        lx = max(0, min(w - tw - 8, x1))
        ly = max(0, y1 - th - 4) if y1 >= th + 4 else y1
        draw.rectangle([lx, ly, lx + tw + 6, ly + th + 4], fill=(*rgb, 235))
        draw.text((lx + 3, ly + 1), tag, fill=(255, 255, 255, 255), font=font)

    return Image.alpha_composite(base, overlay).convert("RGB")


def _draw_cursor(
    img: Image.Image,
    cursor_x: int,
    cursor_y: int,
    origin_x: int,
    origin_y: int,
    orig_w: int,
    orig_h: int,
) -> Image.Image:
    w, h = img.size
    px = int(round((cursor_x - origin_x) * (w / float(orig_w))))
    py = int(round((cursor_y - origin_y) * (h / float(orig_h))))
    if not (0 <= px < w and 0 <= py < h):
        return img
    draw = ImageDraw.Draw(img)
    r = 12
    draw.ellipse([px - r, py - r, px + r, py + r], outline=(255, 30, 30), width=2)
    draw.line([(px - r - 6, py), (px + r + 6, py)], fill=(255, 30, 30), width=2)
    draw.line([(px, py - r - 6), (px, py + r + 6)], fill=(255, 30, 30), width=2)
    font = _load_font(12)
    tag = f"cursor({cursor_x},{cursor_y})"
    bbox = draw.textbbox((0, 0), tag, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = min(w - tw - 8, px + 14)
    ty = max(2, py - th - 14)
    draw.rectangle([tx - 2, ty - 1, tx + tw + 4, ty + th + 3], fill=(220, 20, 20))
    draw.text((tx + 1, ty), tag, fill=(255, 255, 255), font=font)
    return img


def take_screenshot(
    output_path: str | None = None,
    monitor: int | None = None,
    window_query: str | None = None,
    region: str | None = None,
    grid_step: int | None = None,
    annotate: bool = False,
    show_cursor: bool = False,
    max_width: int | None = None,
    img_format: str = "png",
    quality: int = 85,
) -> dict[str, Any]:
    """Capture screen/monitor/window/region with optional coordinate grid and UIA Set-of-Mark."""
    win32_core.enable_dpi_awareness()
    desktop = win32_core.check_input_desktop()
    if not desktop["accessible"]:
        if desktop.get("isolated_desktop"):
            raise PermissionError(
                f"Process is on isolated desktop '{desktop.get('thread_desktop')}' instead of '{desktop.get('desktop')}'. "
                "Screenshot requires running on the interactive Windows desktop."
            )
        raise PermissionError(
            "Windows Secure Desktop (UAC or Lock Screen) is active; screenshot cannot capture Secure Desktop."
        )

    target_win = None
    capture_box: dict[str, int] | None = None

    mss_cls = getattr(mss, "MSS", mss.mss)
    with mss_cls() as sct:
        if region:
            r = _parse_region(region)
            capture_box = {"left": r["x"], "top": r["y"], "width": r["width"], "height": r["height"]}
        elif window_query:
            target_win = win32_core.find_window(window_query)
            if not target_win:
                raise ValueError(f"Window not found: {window_query}")
            wr = target_win["rect"]
            if wr["width"] <= 0 or wr["height"] <= 0:
                raise ValueError(f"Window '{target_win['title']}' has invalid/minimized dimensions")
            capture_box = {"left": wr["x"], "top": wr["y"], "width": wr["width"], "height": wr["height"]}
        elif monitor is not None:
            # mss.monitors[0] is all monitors combined; 1..N are individual monitors
            if monitor < 0 or monitor >= len(sct.monitors):
                raise ValueError(f"Monitor index {monitor} out of range (0..{len(sct.monitors) - 1})")
            m = sct.monitors[monitor]
            capture_box = {"left": m["left"], "top": m["top"], "width": m["width"], "height": m["height"]}
        else:
            # Default: primary monitor (index 1 if available, else combined 0)
            m = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            capture_box = {"left": m["left"], "top": m["top"], "width": m["width"], "height": m["height"]}

        raw = sct.grab(capture_box)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    orig_w, orig_h = img.size
    origin_x = capture_box["left"]
    origin_y = capture_box["top"]

    # Optional downscale BEFORE drawing text overlays so grid/ID labels stay razor sharp
    if max_width and orig_w > max_width:
        ratio = max_width / float(orig_w)
        new_h = max(1, int(round(orig_h * ratio)))
        img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)

    annotated_elements: list[dict[str, Any]] | None = None
    if annotate:
        try:
            uia_res = uia_helper.collect_elements(
                window_query=window_query,
                max_elements=100,
                timeout=3.5,
                save_cache=True,
            )
            annotated_elements = uia_res["elements"]
            img = _draw_annotations(img, annotated_elements, origin_x, origin_y, orig_w, orig_h)
        except Exception:
            annotated_elements = []

    if grid_step is not None and grid_step > 0:
        img = _draw_grid(img, origin_x, origin_y, orig_w, orig_h, step=grid_step)

    pos = win32_core.get_cursor_pos()
    if show_cursor and pos is not None:
        img = _draw_cursor(img, pos[0], pos[1], origin_x, origin_y, orig_w, orig_h)

    ext = "jpg" if img_format.lower() in ("jpg", "jpeg") else "png"
    out_path = Path(output_path).resolve() if output_path else state.get_default_screenshot_path(ext)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if ext == "jpg":
        img.save(out_path, format="JPEG", quality=quality, optimize=True)
    else:
        img.save(out_path, format="PNG", optimize=True)

    result: dict[str, Any] = {
        "path": str(out_path),
        "screen_rect": {
            "x": origin_x,
            "y": origin_y,
            "width": orig_w,
            "height": orig_h,
        },
        "image_size": {"width": img.size[0], "height": img.size[1]},
        "scale_to_screen": {
            "x": round(orig_w / float(img.size[0]), 4),
            "y": round(orig_h / float(img.size[1]), 4),
        },
        "cursor": list(pos) if pos is not None else None,
        "grid_step": grid_step,
        "annotated": annotate,
    }
    if target_win:
        result["window"] = target_win["title"]
    if annotated_elements is not None:
        result["elements_count"] = len(annotated_elements)
        result["elements"] = [
            {
                "id": e["id"],
                "type": e["type"],
                "name": e["name"],
                "center": e["center"],
            }
            for e in annotated_elements
        ]
    return result
