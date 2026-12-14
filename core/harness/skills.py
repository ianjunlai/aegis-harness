from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from config import PROJECT_ROOT


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Extract optional YAML frontmatter metadata and markdown body from SKILL.md."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return {}, text

    closing_index = next(
        (
            index
            for index, line in enumerate(lines[1:], start=1)
            if line.rstrip("\r\n") == "---"
        ),
        None,
    )
    if closing_index is None:
        return {}, text

    frontmatter = "".join(lines[1:closing_index])
    body = "".join(lines[closing_index + 1 :]).strip()
    try:
        meta = yaml.safe_load(frontmatter) or {}
    except yaml.YAMLError:
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    return meta, body


class SkillLoader:
    """Scans and progressively loads markdown skill definitions from skills/*/SKILL.md."""

    def __init__(self, skills_dir: Path | None = None) -> None:
        self.skills_dir = (skills_dir or (PROJECT_ROOT / "skills")).resolve()
        self._registry: dict[str, dict[str, Any]] = {}
        self.scan()

    def scan(self) -> None:
        """Scan the skills directory and rebuild the in-memory skill catalog."""
        self._registry.clear()
        if not self.skills_dir.exists():
            return

        for directory in sorted(self.skills_dir.iterdir()):
            if not directory.is_dir():
                continue
            manifest = directory / "SKILL.md"
            if not manifest.exists():
                continue
            if not manifest.resolve().is_relative_to(self.skills_dir):
                continue

            raw = manifest.read_text(encoding="utf-8")
            meta, body = parse_frontmatter(raw)

            raw_name = meta.get("name")
            name = raw_name.strip() if isinstance(raw_name, str) else ""
            name = name or directory.name

            raw_desc = meta.get("description")
            desc = raw_desc.strip() if isinstance(raw_desc, str) else ""
            desc = desc or body.split("\n", 1)[0].lstrip("#").strip()

            self._registry[name] = {
                "name": name,
                "description": desc,
                "default_goal": meta.get("default_goal"),
                "meta": meta,
                "content": raw,
            }

    def list_skills(self) -> str:
        """Return a bulleted skill catalog suitable for system prompt injection."""
        if not self._registry:
            return "(no skills found)"
        return "\n".join(
            f"- {skill['name']}: {skill['description']}"
            for skill in self._registry.values()
        )

    def load_skill(self, name: str) -> str:
        """Return full SKILL.md content by name or an informative error message."""
        skill = self._registry.get(name)
        if not skill:
            available = ", ".join(self._registry.keys()) or "(none)"
            return f"Skill not found: {name}. Available: {available}"
        return str(skill["content"])

    def get_skill(self, name: str) -> dict[str, Any] | None:
        """Return structured metadata and content for a skill if present."""
        return self._registry.get(name)

    def tool_schema(self) -> dict[str, Any]:
        """Return the model-facing schema for the load_skill tool."""
        return {
            "name": "load_skill",
            "description": "Load the full content of a skill by name.",
            "input_schema": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        }