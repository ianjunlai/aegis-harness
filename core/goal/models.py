from __future__ import annotations

from dataclasses import dataclass

DEFAULT_EVALUATOR_MAX_TOKENS = 512
DEFAULT_STOP_HOOK_BLOCK_CAP = 8
MAX_GOAL_LENGTH = 4000
CLEAR_ALIASES = {"clear", "stop", "off", "reset", "none", "cancel"}


class GoalError(Exception):
    """Raised when a goal command or evaluator response cannot be used safely."""


@dataclass
class GoalState:
    """Mutable state for an active session-scoped goal."""

    condition: str
    iterations: int
    set_at: float
    tokens_at_start: int
    last_reason: str | None = None


@dataclass(frozen=True)
class GoalEvaluation:
    """Structured verdict produced by the independent goal evaluator."""

    ok: bool
    reason: str
    impossible: bool = False


@dataclass(frozen=True)
class StopDecision:
    """Action returned by GoalController at the turn exit boundary."""

    action: str
    reason: str = ""


@dataclass(frozen=True)
class SessionResult:
    """Final outcome of a session query turn."""

    text: str
    status: str
    reason: str = ""