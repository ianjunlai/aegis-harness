from __future__ import annotations

import json
import threading
import uuid
from collections import deque
from typing import Any, Callable

from backend.router.models import (
    ContentBlock,
    ModelResponse,
    TextBlock,
    ToolUseBlock,
    UsageStats,
)

MockHandler = Callable[[dict[str, Any]], list[ContentBlock] | str]


class MockProvider:
    """Offline deterministic model simulator for zero-cost testing and demos."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._scripted_queues: dict[str, deque[MockHandler | str | list[ContentBlock]]] = {}

    def enqueue_response(
        self,
        role: str,
        response: MockHandler | str | list[ContentBlock],
    ) -> None:
        """Queue a deterministic scripted response or handler for a specific role."""
        with self._lock:
            self._scripted_queues.setdefault(role, deque()).append(response)

    def clear_scripts(self) -> None:
        """Remove all queued scripted responses."""
        with self._lock:
            self._scripted_queues.clear()

    def generate(
        self,
        *,
        role: str,
        provider: str,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        escalated: bool = False,
    ) -> ModelResponse:
        """Produce a deterministic ModelResponse matching the requested role."""
        request_ctx = {
            "role": role,
            "provider": provider,
            "model": model,
            "system": system,
            "messages": messages,
            "tools": tools or [],
            "escalated": escalated,
        }

        blocks = self._pop_scripted(role, request_ctx)
        if blocks is None:
            blocks = self._default_blocks(role, system, messages)

        stop_reason = (
            "tool_use"
            if any(isinstance(b, ToolUseBlock) for b in blocks)
            else "end_turn"
        )

        # Estimate realistic mock token counts from prompt and response lengths
        prompt_chars = len(system) + len(json.dumps(messages, ensure_ascii=False, default=str))
        output_chars = sum(
            len(b.text) if isinstance(b, TextBlock) else len(json.dumps(b.input, default=str))
            for b in blocks
        )
        usage = UsageStats(
            input_tokens=max(32, prompt_chars // 4),
            output_tokens=max(16, output_chars // 4),
        )

        return ModelResponse(
            id=f"mock_{uuid.uuid4().hex[:12]}",
            model=model,
            provider=provider,
            role=role,
            content=blocks,
            stop_reason=stop_reason,
            usage=usage,
            escalated=escalated,
        )

    def _pop_scripted(
        self,
        role: str,
        ctx: dict[str, Any],
    ) -> list[ContentBlock] | None:
        with self._lock:
            queue = self._scripted_queues.get(role)
            if not queue:
                return None
            item = queue.popleft()

        if callable(item):
            result = item(ctx)
            return self._normalize_blocks(result)
        return self._normalize_blocks(item)

    @staticmethod
    def _normalize_blocks(raw: str | list[ContentBlock]) -> list[ContentBlock]:
        if isinstance(raw, str):
            return [TextBlock(text=raw)]
        return raw

    @staticmethod
    def _default_blocks(
        role: str,
        system: str,
        messages: list[dict[str, Any]],
    ) -> list[ContentBlock]:
        """Generate role-appropriate fallback responses when no script is queued."""
        if role == "evaluator":
            transcript_blob = json.dumps(messages, ensure_ascii=False, default=str)
            if "exit_code=0" in transcript_blob:
                payload = {
                    "ok": True,
                    "impossible": False,
                    "reason": "Verified exit_code=0 in execution transcript.",
                }
            else:
                payload = {
                    "ok": False,
                    "impossible": False,
                    "reason": "Missing verified command execution evidence (exit_code=0).",
                }
            return [TextBlock(text=json.dumps(payload))]

        if role == "batch_worker":
            payload = {
                "status": "ok",
                "summary": "Mock batch worker analysis completed.",
                "findings": [],
            }
            return [TextBlock(text=json.dumps(payload))]

        if role == "compactor":
            return [
                TextBlock(
                    text="## Context Checkpoint\n- Preserved active task state and tool outputs."
                )
            ]

        return [
            TextBlock(
                text="[Mock Coordinator] Task analyzed and completed. exit_code=0"
            )
        ]