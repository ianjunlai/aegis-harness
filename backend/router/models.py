from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class TextBlock:
    """Normalized text content block compatible with Anthropic SDK responses."""

    text: str
    type: Literal["text"] = "text"


@dataclass
class ToolUseBlock:
    """Normalized tool invocation block compatible with Anthropic SDK responses."""

    id: str
    name: str
    input: dict[str, Any]
    type: Literal["tool_use"] = "tool_use"


ContentBlock = TextBlock | ToolUseBlock


@dataclass
class UsageStats:
    """Token accounting metadata for a single model invocation."""

    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class ModelResponse:
    """Unified model response object."""

    id: str
    model: str
    provider: str
    role: str
    content: list[ContentBlock]
    stop_reason: str = "end_turn"
    usage: UsageStats = field(default_factory=UsageStats)
    escalated: bool = False


@dataclass
class ProviderStats:
    """Aggregated call and token metrics for a single provider tier."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    errors: int = 0


class RouterLedger:
    """Thread-safe metrics collector tracking tiered model usage and escalations."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.total_calls: int = 0
        self.fallback_count: int = 0
        self.by_provider: dict[str, ProviderStats] = {}
        self.by_role: dict[str, int] = {}

    def record(
        self,
        *,
        provider: str,
        role: str,
        usage: UsageStats,
        escalated: bool = False,
    ) -> None:
        """Record a completed model invocation into the ledger."""
        with self._lock:
            self.total_calls += 1
            if escalated:
                self.fallback_count += 1

            self.by_role[role] = self.by_role.get(role, 0) + 1

            stats = self.by_provider.setdefault(provider, ProviderStats())
            stats.calls += 1
            stats.input_tokens += usage.input_tokens
            stats.output_tokens += usage.output_tokens

    def record_error(self, provider: str) -> None:
        """Increment error counter for a provider tier."""
        with self._lock:
            stats = self.by_provider.setdefault(provider, ProviderStats())
            stats.errors += 1

    def snapshot(self) -> dict[str, Any]:
        """Return a serializable dictionary snapshot for SSE streaming and UI display."""
        with self._lock:
            return {
                "total_calls": self.total_calls,
                "fallback_count": self.fallback_count,
                "by_role": dict(self.by_role),
                "by_provider": {
                    name: {
                        "calls": s.calls,
                        "input_tokens": s.input_tokens,
                        "output_tokens": s.output_tokens,
                        "errors": s.errors,
                    }
                    for name, s in self.by_provider.items()
                },
            }