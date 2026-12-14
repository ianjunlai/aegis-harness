from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any


class MemoryManager:
    """Manages durable project-scoped memories under <workdir>/.memory/."""

    def __init__(self, workdir: Path, memory_dir: Path | None = None) -> None:
        self.workdir = workdir.resolve()
        self.memory_dir = (memory_dir or (self.workdir / ".memory")).resolve()
        self.index_path = self.memory_dir / "MEMORY.md"
        self.records_path = self.memory_dir / "records.jsonl"

    def read_index(self) -> str:
        """Read the concise MEMORY.md index for system prompt injection."""
        if not self.index_path.exists():
            return ""
        return self.index_path.read_text(encoding="utf-8").strip()

    def list_entries(self) -> list[dict[str, Any]]:
        """Load all structured memory records from records.jsonl."""
        if not self.records_path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for line in self.records_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                if isinstance(rec, dict):
                    entries.append(rec)
            except json.JSONDecodeError:
                continue
        return entries

    def save_memory(
        self,
        title: str,
        content: str,
        category: str = "general",
    ) -> str:
        """Persist a new memory record and refresh MEMORY.md index."""
        clean_title = title.strip()
        clean_content = content.strip()
        if not clean_title or not clean_content:
            return "Error: title and content must be non-empty"

        self.memory_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "id": f"mem_{time.time_ns()}",
            "title": clean_title,
            "category": category.strip() or "general",
            "content": clean_content,
            "ts": time.time(),
        }
        with self.records_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

        self._rebuild_index()
        return f"Saved memory '{clean_title}' [{record['category']}]"

    def search_memory(self, query: str, limit: int = 5) -> str:
        """Search stored memory records by case-insensitive keyword overlap."""
        tokens = [
            tok for tok in re.split(r"\W+", query.lower()) if len(tok) >= 2
        ]
        entries = self.list_entries()
        if not entries:
            return "(no memories stored)"
        if not tokens:
            selected = entries[-limit:]
        else:
            scored: list[tuple[int, dict[str, Any]]] = []
            for entry in entries:
                haystack = (
                    f"{entry.get('title', '')} "
                    f"{entry.get('category', '')} "
                    f"{entry.get('content', '')}"
                ).lower()
                score = sum(1 for tok in tokens if tok in haystack)
                if score > 0:
                    scored.append((score, entry))
            scored.sort(key=lambda pair: (pair[0], pair[1].get("ts", 0)), reverse=True)
            selected = [entry for _, entry in scored[:limit]]

        if not selected:
            return "(no matching memories)"
        return "\n".join(
            f"- [{e.get('category', 'general')}] {e.get('title', '')}: {e.get('content', '')}"
            for e in selected
        )

    def _rebuild_index(self) -> None:
        entries = self.list_entries()
        lines = ["# Project Memory Index", ""]
        for entry in entries[-50:]:
            lines.append(
                f"- [{entry.get('category', 'general')}] "
                f"**{entry.get('title', '')}**: {entry.get('content', '')}"
            )
        self.index_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def register_tools(self, registry: Any) -> None:
        """Register save_memory and search_memory tools into a ToolRegistry."""
        registry.register(
            {
                "name": "save_memory",
                "description": "Save a durable project convention, command, or debugging lesson.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "content": {"type": "string"},
                        "category": {"type": "string"},
                    },
                    "required": ["title", "content"],
                },
            },
            self.save_memory,
        )
        registry.register(
            {
                "name": "search_memory",
                "description": "Search durable project memories by keyword.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer"},
                    },
                    "required": ["query"],
                },
            },
            self.search_memory,
        )