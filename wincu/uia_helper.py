"""Windows UI Automation (UIA) inspection for interactive elements and modal dialogs."""

from __future__ import annotations

from collections import deque
import time
from typing import Any

import uiautomation as auto

from . import state, win32_core

INTERACTIVE_TYPES = {
    "ButtonControl",
    "EditControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "MenuItemControl",
    "TabItemControl",
    "HyperlinkControl",
    "ListItemControl",
    "TreeItemControl",
    "SliderControl",
    "SplitButtonControl",
    "SpinButtonControl",
    "MenuBarControl",
    "DataItemControl",
    "DocumentControl",
}

DIALOG_TEXT_TYPES = {"TextControl", "EditControl", "DocumentControl"}


def _safe_rect(ctrl: Any) -> dict[str, int] | None:
    try:
        r = ctrl.BoundingRectangle
        if not r:
            return None
        w = int(r.right - r.left)
        h = int(r.bottom - r.top)
        if w <= 1 or h <= 1:
            return None
        return {
            "x": int(r.left),
            "y": int(r.top),
            "width": w,
            "height": h,
        }
    except Exception:
        return None


def _get_value_preview(ctrl: Any) -> str | None:
    try:
        vp = ctrl.GetValuePattern()
        if vp is not None:
            val = vp.Value
            if val is not None:
                s = str(val)
                return s[:120] if len(s) > 120 else s
    except Exception:
        pass
    try:
        tp = ctrl.GetTogglePattern()
        if tp is not None:
            return f"toggle:{tp.ToggleState}"
    except Exception:
        pass
    return None


def _rect_intersects(a: dict[str, int], b: dict[str, int]) -> bool:
    return not (
        a["x"] + a["width"] <= b["x"]
        or b["x"] + b["width"] <= a["x"]
        or a["y"] + a["height"] <= b["y"]
        or b["y"] + b["height"] <= a["y"]
    )


def _walk_uia(
    root_ctrl: Any,
    clip_rect: dict[str, int] | None,
    max_depth: int = 10,
    max_elements: int = 120,
    timeout: float = 4.0,
    include_all: bool = False,
    text_filter: str | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Breadth-first UIA traversal with strict timeout and element budget."""
    deadline = time.monotonic() + timeout
    flt = text_filter.lower() if text_filter else None
    elements: list[dict[str, Any]] = []
    truncated = False
    seen_rects: set[tuple[str, str, int, int, int, int]] = set()

    queue: deque[tuple[Any, int]] = deque([(root_ctrl, 0)])
    visited_nodes = 0
    max_nodes = 1500

    while queue:
        if time.monotonic() > deadline or len(elements) >= max_elements or visited_nodes >= max_nodes:
            truncated = True
            break
        ctrl, depth = queue.popleft()
        visited_nodes += 1

        try:
            ctype = ctrl.ControlTypeName or ""
            is_offscreen = bool(ctrl.IsOffscreen)
        except Exception:
            continue

        if is_offscreen and depth > 0:
            continue

        if depth > 0:
            rect = _safe_rect(ctrl)
            if rect and (clip_rect is None or _rect_intersects(rect, clip_rect)):
                is_interactive = ctype in INTERACTIVE_TYPES
                try:
                    name = (ctrl.Name or "").strip()
                except Exception:
                    name = ""
                try:
                    enabled = bool(ctrl.IsEnabled)
                except Exception:
                    enabled = True
                try:
                    auto_id = (ctrl.AutomationId or "").strip()
                except Exception:
                    auto_id = ""

                keep = include_all or is_interactive
                # Skip huge empty containers like whole-page DocumentControl unless explicitly requested
                if ctype == "DocumentControl" and not include_all and (rect["width"] > 900 and rect["height"] > 600):
                    keep = False
                if keep and not name and not auto_id and ctype not in ("EditControl", "SliderControl", "CheckBoxControl", "ComboBoxControl"):
                    keep = False

                if keep and flt:
                    haystack = f"{name} {auto_id} {ctype}".lower()
                    if flt not in haystack:
                        keep = False

                if keep:
                    dedup_key = (ctype, name, rect["x"], rect["y"], rect["width"], rect["height"])
                    if dedup_key not in seen_rects:
                        seen_rects.add(dedup_key)
                        cx = rect["x"] + rect["width"] // 2
                        cy = rect["y"] + rect["height"] // 2
                        item: dict[str, Any] = {
                            "id": len(elements) + 1,
                            "type": ctype.replace("Control", ""),
                            "name": name[:120],
                            "rect": rect,
                            "center": [cx, cy],
                            "enabled": enabled,
                        }
                        if auto_id:
                            item["automation_id"] = auto_id[:80]
                        val = _get_value_preview(ctrl)
                        if val:
                            item["value"] = val
                        elements.append(item)

        if depth < max_depth:
            try:
                children = ctrl.GetChildren()
            except Exception:
                children = []
            for child in children:
                queue.append((child, depth + 1))

    return elements, truncated


def collect_elements(
    window_query: str | None = None,
    max_depth: int = 10,
    max_elements: int = 120,
    timeout: float = 4.0,
    include_all: bool = False,
    text_filter: str | None = None,
    save_cache: bool = True,
) -> dict[str, Any]:
    """Inspect interactive UIA elements of the foreground or matching window."""
    win32_core.enable_dpi_awareness()

    target_win: dict[str, Any] | None = None
    if window_query:
        target_win = win32_core.find_window(window_query)
        if not target_win:
            raise ValueError(f"Window not found: {window_query}")
        hwnd = target_win["hwnd"]
    else:
        hwnd = int(win32_core.user32.GetForegroundWindow() or 0)
        target_win = win32_core.get_window_info(hwnd) if hwnd else None

    if not hwnd or not target_win:
        raise RuntimeError("No active target window found")

    with auto.UIAutomationInitializerInThread():
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            raise RuntimeError(f"UIA could not attach to HWND {hwnd}")
        elements, truncated = _walk_uia(
            root_ctrl=root,
            clip_rect=target_win["rect"],
            max_depth=max_depth,
            max_elements=max_elements,
            timeout=timeout,
            include_all=include_all,
            text_filter=text_filter,
        )

    payload = {
        "window": {
            "hwnd": target_win["hwnd"],
            "title": target_win["title"],
            "process": target_win["process"],
            "rect": target_win["rect"],
            "elevated": target_win["elevated"],
        },
        "count": len(elements),
        "truncated": truncated,
        "elements": elements,
    }
    if save_cache:
        state.save_elements_cache(payload)
    return payload


def detect_dialogs(timeout: float = 3.5) -> dict[str, Any]:
    """Scan visible modal dialogs, alerts, file pickers, and popups with clickable buttons."""
    win32_core.enable_dpi_awareness()
    desktop_status = win32_core.check_input_desktop()
    all_wins = win32_core.list_windows(include_all=False)

    candidate_hwnds: list[int] = []
    seen_hwnds: set[int] = set()

    # 1. Explicit Win32 dialogs / modal popups
    for w in all_wins:
        if w["is_dialog"] or w["class"] == "#32770":
            if w["hwnd"] not in seen_hwnds:
                seen_hwnds.add(w["hwnd"])
                candidate_hwnds.append(w["hwnd"])

    # 2. Foreground window if it might host an in-app modal/dialog child
    fg = int(win32_core.user32.GetForegroundWindow() or 0)
    fg_info = win32_core.get_window_info(fg) if fg else None

    dialogs: list[dict[str, Any]] = []
    cached_buttons: list[dict[str, Any]] = []
    next_id = 1

    with auto.UIAutomationInitializerInThread():
        # Check top-level Win32 dialogs
        for hwnd in candidate_hwnds:
            info = win32_core.get_window_info(hwnd)
            if not info:
                continue
            ctrl = auto.ControlFromHandle(hwnd)
            if not ctrl:
                continue
            texts, buttons, next_id = _extract_dialog_details(ctrl, info["rect"], next_id, timeout=1.5)
            dialogs.append(
                {
                    "hwnd": info["hwnd"],
                    "title": info["title"],
                    "process": info["process"],
                    "class": info["class"],
                    "elevated": info["elevated"],
                    "rect": info["rect"],
                    "texts": texts,
                    "buttons": buttons,
                }
            )
            cached_buttons.extend(buttons)

        # Also check child WindowControls inside foreground window (Electron/Chrome/WPF modals)
        if fg and fg not in seen_hwnds and fg_info:
            try:
                fg_ctrl = auto.ControlFromHandle(fg)
                if fg_ctrl:
                    for child in fg_ctrl.GetChildren():
                        if child.ControlTypeName in ("WindowControl", "PaneControl") and not child.IsOffscreen:
                            # Heuristic: child WindowControl is typically an in-app modal/dialog
                            if child.ControlTypeName == "WindowControl":
                                rect = _safe_rect(child)
                                if rect:
                                    texts, buttons, next_id = _extract_dialog_details(child, rect, next_id, timeout=1.2)
                                    if buttons or texts:
                                        dialogs.append(
                                            {
                                                "hwnd": fg,
                                                "title": (child.Name or fg_info["title"]).strip(),
                                                "process": fg_info["process"],
                                                "class": "UIA:ChildWindow",
                                                "elevated": fg_info["elevated"],
                                                "rect": rect,
                                                "texts": texts,
                                                "buttons": buttons,
                                            }
                                        )
                                        cached_buttons.extend(buttons)
            except Exception:
                pass

    if cached_buttons:
        state.save_elements_cache(
            {
                "source": "dialogs",
                "count": len(cached_buttons),
                "elements": cached_buttons,
            }
        )

    return {
        "secure_desktop_active": not desktop_status["accessible"],
        "desktop": desktop_status,
        "count": len(dialogs),
        "dialogs": dialogs,
    }


def _extract_dialog_details(
    root_ctrl: Any,
    clip_rect: dict[str, int],
    start_id: int,
    timeout: float = 1.5,
) -> tuple[list[str], list[dict[str, Any]], int]:
    deadline = time.monotonic() + timeout
    texts: list[str] = []
    buttons: list[dict[str, Any]] = []
    seen_texts: set[str] = set()
    next_id = start_id

    queue: deque[tuple[Any, int]] = deque([(root_ctrl, 0)])
    nodes = 0
    while queue and nodes < 400 and time.monotonic() < deadline:
        ctrl, depth = queue.popleft()
        nodes += 1
        try:
            ctype = ctrl.ControlTypeName or ""
            if ctrl.IsOffscreen and depth > 0:
                continue
            name = (ctrl.Name or "").strip()
        except Exception:
            continue

        if depth > 0:
            if ctype in DIALOG_TEXT_TYPES and name and name not in seen_texts:
                seen_texts.add(name)
                texts.append(name[:300])
            elif ctype in ("ButtonControl", "HyperlinkControl", "CheckBoxControl", "RadioButtonControl"):
                rect = _safe_rect(ctrl)
                if rect and _rect_intersects(rect, clip_rect) and name:
                    buttons.append(
                        {
                            "id": next_id,
                            "type": ctype.replace("Control", ""),
                            "name": name[:120],
                            "rect": rect,
                            "center": [rect["x"] + rect["width"] // 2, rect["y"] + rect["height"] // 2],
                            "enabled": bool(getattr(ctrl, "IsEnabled", True)),
                        }
                    )
                    next_id += 1

        if depth < 8:
            try:
                for ch in ctrl.GetChildren():
                    queue.append((ch, depth + 1))
            except Exception:
                pass

    return texts[:20], buttons, next_id
