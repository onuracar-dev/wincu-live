"""win-cu turbo: Ultra-Low-Latency Windows Computer-Use Engine for AI Agents."""

__version__ = "0.2.0-turbo"

# Ensure Per-Monitor DPI Awareness v2 before any submodule imports pyautogui/uiautomation
from . import win32_core as _win32_core

_win32_core.enable_dpi_awareness()

