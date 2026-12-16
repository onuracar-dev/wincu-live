"""State management, failsafe stop lockfile, element cache, and action audit log."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Standard exit codes for AI agents to handle deterministically
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_FAILSAFE = 2
EXIT_SECURITY_BLOCK = 3  # UAC / Secure Desktop / UIPI elevated target

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def get_state_dir() -> Path:
    env_dir = os.environ.get("WINCU_STATE_DIR")
    base = Path(env_dir) if env_dir else (PROJECT_ROOT / ".cu_state")
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_stop_file() -> Path:
    return get_state_dir() / "STOP"


def is_stopped() -> bool:
    return get_stop_file().exists()


def set_stopped(reason: str = "Stopped by user") -> Path:
    stop_file = get_stop_file()
    stop_file.write_text(
        json.dumps(
            {
                "stopped_at": datetime.now(timezone.utc).isoformat(),
                "reason": reason,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return stop_file


def clear_stopped() -> bool:
    stop_file = get_stop_file()
    if stop_file.exists():
        stop_file.unlink()
        return True
    return False


def get_elements_cache_path() -> Path:
    return get_state_dir() / "last_elements.json"


def save_elements_cache(data: dict[str, Any]) -> Path:
    path = get_elements_cache_path()
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_elements_cache() -> dict[str, Any] | None:
    path = get_elements_cache_path()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def get_default_screenshot_path(ext: str = "png") -> Path:
    return get_state_dir() / f"latest.{ext.lstrip('.')}"


def log_action(command: str, params: dict[str, Any], result: dict[str, Any]) -> None:
    """Append an audit line to .cu_state/actions.jsonl."""
    try:
        log_path = get_state_dir() / "actions.jsonl"
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "cmd": command,
            "params": params,
            "ok": result.get("ok", False),
            "error": result.get("error"),
        }
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        # Logging must never break execution
        pass
