"""4-Tier Risk Safety Gate supporting DRIVE / GUIDE / DRY-RUN modes + SAFE / AUTO / TURBO confirmation tiers."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable

from .action_dsl import ActionOp

TIER_SAFE_READ = 0
TIER_NORMAL = 1
TIER_CAUTION = 2
TIER_CRITICAL = 3

_CRITICAL_TARGET_RE = re.compile(
    r"\b(send|submit|pay|purchase|checkout|buy\s+now|transfer|wire|delete\s+permanently|empty\s+trash|"
    r"format|erase|unsubscribe|sign\s+out|gönder|öde|satın\s+al|kalıcı\s+olarak\s+sil|onayla\s+ve\s+öde)\b",
    re.IGNORECASE,
)

_DESTRUCTIVE_TEXT_RE = re.compile(
    r"(rm\s+-rf|remove-item\s+.*-recurse|format\s+[a-z]:|del\s+/[fsq]|rd\s+/s|shutdown\s+/|reg\s+delete|diskpart)",
    re.IGNORECASE,
)

_SENSITIVE_WINDOW_RE = re.compile(
    r"(1password|bitwarden|keepass|proton\s*pass|lastpass|dashlane|windows\s+security|password|parola|bank|checkout|ödeme)",
    re.IGNORECASE,
)

_CAUTION_COMBOS = {"alt+f4", "ctrl+w", "ctrl+f4", "ctrl+q", "win+l"}


@dataclass
class RiskDecision:
    allowed: bool
    decision: str  # allow | dry_run | confirm_needed | block_guide | denied
    tier: int
    reason: str
    summary: str


def classify_op(op: ActionOp, active_window: str = "") -> tuple[int, str, str]:
    """Classify an ActionOp into Risk Tier 0..3 with human-readable reason and summary."""
    code = op.op.upper()
    args = op.args

    if code in ("MOVE", "W", "N", "DONE", "S", "GUIDE"):
        return TIER_SAFE_READ, "read_or_navigation", f"{code}"

    if code == "QUIT_SELF":
        return TIER_NORMAL, "quit_self", "Skydive kapat"

    if code == "CLOSE_WIN":
        target = str(args.get("target", ""))
        if args.get("force"):
            return TIER_CRITICAL, "force_terminate_app", f"Zorla kapat (kaydetmeden): {target}"
        return TIER_CAUTION, "close_window", f"Pencere kapat: {target}"

    if code == "K":
        combo = str(args.get("combo", "")).lower().replace(" ", "")
        if combo in _CAUTION_COMBOS:
            return TIER_CAUTION, f"close_hotkey:{combo}", f"Kısayol: {combo}"
        return TIER_NORMAL, "hotkey", f"Kısayol: {combo}"

    if code == "P":
        key = str(args.get("key", "")).lower()
        if key in ("delete", "del"):
            return TIER_CAUTION, "delete_key", "Delete tuşu"
        return TIER_NORMAL, "press_key", f"Tuş: {key}"

    if code in ("T", "TE"):
        txt = str(args.get("text", ""))
        if _DESTRUCTIVE_TEXT_RE.search(txt):
            return TIER_CRITICAL, "destructive_command_text", f"Tehlikeli komut yazımı ({len(txt)} kar.)"
        if _SENSITIVE_WINDOW_RE.search(active_window or ""):
            return TIER_CRITICAL, "sensitive_window_typing", f"Hassas pencerede yazma ({len(txt)} kar.)"
        return TIER_NORMAL, "type_text", f"Metin yaz ({len(txt)} kar.)"

    if code in ("VCLICK", "SMART_CLICK"):
        tgt = str(args.get("target", ""))
        if _CRITICAL_TARGET_RE.search(tgt):
            return TIER_CRITICAL, f"critical_button:{tgt[:32]}", f"Kritik tık: {tgt[:36]}"
        return TIER_NORMAL, "smart_click", f"Tıkla: {tgt[:36]}"

    if code in ("L", "R", "D", "MID"):
        if _SENSITIVE_WINDOW_RE.search(active_window or ""):
            return TIER_CAUTION, "click_in_sensitive_window", f"Hassas pencerede tık ({code})"
        return TIER_NORMAL, "click", f"Tık ({code})"

    return TIER_NORMAL, "standard_action", f"{code}"


class SafetyGate:
    """Evaluates actions against operating mode (drive|guide|dry_run) and risk tier (safe|auto|turbo)."""

    def __init__(
        self,
        operating_mode: str = "drive",
        safety_level: str = "auto",
        confirm_callback: Callable[[RiskDecision], bool] | None = None,
    ) -> None:
        self.operating_mode = operating_mode  # drive | guide | dry_run
        self.safety_level = safety_level      # safe | auto | turbo
        self.confirm_callback = confirm_callback

    def evaluate(self, op: ActionOp, active_window: str = "") -> RiskDecision:
        tier, reason, summary = classify_op(op, active_window=active_window)

        if self.operating_mode == "guide":
            if tier == TIER_SAFE_READ or op.op.upper() == "QUIT_SELF":
                return RiskDecision(True, "allow", tier, reason, summary)
            return RiskDecision(False, "block_guide", tier, f"blocked_in_guide_mode:{reason}", summary)

        if self.operating_mode == "dry_run":
            if tier == TIER_SAFE_READ:
                return RiskDecision(True, "allow", tier, reason, summary)
            return RiskDecision(True, "dry_run", tier, reason, summary)

        # DRIVE mode risk gating
        need_confirm = False
        if self.safety_level == "safe":
            need_confirm = tier >= TIER_CAUTION
        elif self.safety_level == "auto":
            need_confirm = tier >= TIER_CRITICAL
        else:  # turbo: still confirms truly destructive/payment/credential Tier 3 actions (except user-explicit force close)
            need_confirm = tier >= TIER_CRITICAL and reason != "force_terminate_app"

        if not need_confirm:
            return RiskDecision(True, "allow", tier, reason, summary)

        req = RiskDecision(False, "confirm_needed", tier, reason, summary)
        if self.confirm_callback is None:
            # Fail-closed when no interactive confirmation handler is wired
            return RiskDecision(False, "denied", tier, f"no_confirm_handler:{reason}", summary)

        approved = False
        try:
            approved = bool(self.confirm_callback(req))
        except Exception:
            approved = False
        if approved:
            return RiskDecision(True, "allow", tier, f"user_approved:{reason}", summary)
        return RiskDecision(False, "denied", tier, f"user_denied:{reason}", summary)
