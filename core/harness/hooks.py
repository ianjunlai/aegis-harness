from __future__ import annotations

from collections.abc import Callable
from typing import Any

HOOK_EVENTS = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop")


class HookManager:
    """Manages lifecycle hook registration and short-circuiting event dispatch."""

    def __init__(self) -> None:
        self._hooks: dict[str, list[Callable[..., Any]]] = {
            event: [] for event in HOOK_EVENTS
        }

    def register(self, event: str, callback: Callable[..., Any]) -> None:
        """Register a callback for a supported lifecycle event."""
        if event not in self._hooks:
            raise ValueError(
                f"Unsupported hook event: {event!r}. Expected one of {HOOK_EVENTS}"
            )
        self._hooks[event].append(callback)

    def clear(self, event: str | None = None) -> None:
        """Remove registered callbacks for a specific event or all events."""
        if event is None:
            for key in self._hooks:
                self._hooks[key].clear()
            return
        if event not in self._hooks:
            raise ValueError(f"Unsupported hook event: {event!r}")
        self._hooks[event].clear()

    def trigger(self, event: str, *args: Any) -> Any:
        """Invoke callbacks in registration order and short-circuit on non-None result."""
        if event not in self._hooks:
            raise ValueError(f"Unsupported hook event: {event!r}")
        for callback in self._hooks[event]:
            result = callback(*args)
            if result is not None:
                return result
        return None