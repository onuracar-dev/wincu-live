"""Per-App Context Notes (scoped strictly to the active app) + Saved Multi-Step Routines."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
NOTES_PATH = ROOT / ".cu_state" / "app_notes.json"
ROUTINES_PATH = ROOT / ".cu_state" / "routines.json"

MAX_APPS = 12
MAX_NOTES_PER_APP = 6


def load_app_notes(path: Path = NOTES_PATH) -> dict[str, list[str]]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): [str(x) for x in v[:MAX_NOTES_PER_APP]] for k, v in data.items() if isinstance(v, list)}
    except Exception:
        pass
    return {}


def save_app_notes(notes: dict[str, list[str]], path: Path = NOTES_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(notes, indent=2, ensure_ascii=False), encoding="utf-8")


def add_app_note(app_name: str, note: str, path: Path = NOTES_PATH) -> dict[str, list[str]]:
    app_k = app_name.strip()
    n_txt = note.strip()
    if not app_k or not n_txt:
        return load_app_notes(path)
    notes = load_app_notes(path)
    if app_k not in notes and len(notes) >= MAX_APPS:
        raise ValueError(f"Maximum {MAX_APPS} apps allowed in app_notes.")
    cur = notes.get(app_k, [])
    if n_txt not in cur:
        cur.append(n_txt)
    notes[app_k] = cur[-MAX_NOTES_PER_APP:]
    save_app_notes(notes, path)
    return notes


def remove_app_note(app_name: str, path: Path = NOTES_PATH) -> dict[str, list[str]]:
    notes = load_app_notes(path)
    target_l = app_name.strip().lower()
    notes = {k: v for k, v in notes.items() if k.lower() != target_l}
    save_app_notes(notes, path)
    return notes


def get_notes_for_active_window(active_window: str, path: Path = NOTES_PATH) -> list[str]:
    """Return ONLY notes scoped to the currently active window/process (never leaks notes across apps)."""
    aw = (active_window or "").strip().lower()
    if not aw:
        return []
    notes = load_app_notes(path)
    matched: list[str] = []
    for app_k, items in notes.items():
        if app_k.lower() in aw:
            matched.extend(items)
    return matched[:MAX_NOTES_PER_APP]


def load_routines(path: Path = ROUTINES_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict) and x.get("name") and x.get("goal")]
    except Exception:
        pass
    return []


def save_routine(name: str, goal: str, pinned: bool = False, path: Path = ROUTINES_PATH) -> list[dict[str, Any]]:
    routines = load_routines(path)
    nl = name.strip().lower()
    routines = [r for r in routines if str(r.get("name", "")).lower() != nl]
    routines.insert(0, {"name": name.strip(), "goal": goal.strip(), "pinned": bool(pinned)})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(routines[:30], indent=2, ensure_ascii=False), encoding="utf-8")
    return routines


def match_routine(text: str, path: Path = ROUTINES_PATH) -> dict[str, Any] | None:
    q = (text or "").strip().lower().strip(".!?, ")
    if not q:
        return None
    for r in load_routines(path):
        rn = str(r.get("name", "")).strip().lower()
        if rn and (q == rn or q == f"run {rn}" or q == f"{rn} çalıştır"):
            return r
    return None
