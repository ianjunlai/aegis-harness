from __future__ import annotations

import json
from typing import Any


def block_type(block: Any) -> str | None:
    """Extract content block type from either a dict or SDK object."""
    if isinstance(block, dict):
        return block.get("type")
    return getattr(block, "type", None)


def block_value(block: Any, key: str, default: Any = None) -> Any:
    """Extract a field from either a dict or SDK object."""
    if isinstance(block, dict):
        return block.get(key, default)
    return getattr(block, key, default)


def extract_text(content: Any) -> str:
    """Concatenate all text blocks from a message content payload."""
    if not isinstance(content, list):
        return str(content)
    return "\n".join(
        str(block_value(block, "text", ""))
        for block in content
        if block_type(block) == "text"
    ).strip()


def usage_total(response: Any) -> int:
    """Sum input and output tokens from a model response object."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return 0
    return int(getattr(usage, "input_tokens", 0) or 0) + int(
        getattr(usage, "output_tokens", 0) or 0
    )


class TranscriptFormatter:
    """Formats conversation history into bounded plain-text evidence for the evaluator."""

    def __init__(self, max_characters: int = 24000) -> None:
        self.max_characters = max_characters

    @classmethod
    def plain_content(cls, content: Any) -> str:
        """Render structured text, tool_use, and tool_result blocks into plain text."""
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            return str(content)

        parts: list[str] = []
        for block in content:
            btype = block_type(block)
            if btype == "text":
                parts.append(str(block_value(block, "text", "")))
            elif btype == "tool_use":
                parts.append(
                    "[tool_use "
                    f"{block_value(block, 'name')} "
                    f"{json.dumps(block_value(block, 'input', {}), ensure_ascii=False)}]"
                )
            elif btype == "tool_result":
                parts.append(
                    "[tool_result "
                    f"{cls.plain_content(block_value(block, 'content', ''))}]"
                )
        return "\n".join(part for part in parts if part)

    def format(
        self,
        messages: list[dict[str, Any]],
        max_characters: int | None = None,
    ) -> str:
        """Keep recent complete messages, trimming only an oversized newest message."""
        limit = self.max_characters if max_characters is None else max_characters
        rendered = [
            f"{message.get('role', 'unknown').upper()}:\n"
            f"{self.plain_content(message.get('content', ''))}"
            for message in messages
        ]
        selected: list[str] = []
        size = 0
        for item in reversed(rendered):
            item_size = len(item) + 2
            if not selected and item_size > limit:
                marker = "\n...[middle omitted]...\n"
                available = max(0, limit - len(marker))
                head = available * 3 // 4
                tail = available - head
                if available == 0:
                    selected.append(marker[:limit])
                else:
                    selected.append(item[:head] + marker + item[-tail:])
                break
            if selected and size + item_size > limit:
                break
            selected.append(item)
            size += item_size
        return "\n\n".join(reversed(selected))