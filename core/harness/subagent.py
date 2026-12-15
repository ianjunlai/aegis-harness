from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from core.goal.transcript import block_type, block_value, extract_text
from core.harness.hooks import HookManager
from core.harness.tools import SandboxExecutor, ToolRegistry

ENVIRONMENT_PROMPT = (
    "Windows: prefer dedicated file tools for file operations"
    if os.name == "nt"
    else "Unix-like environment"
)


class SubagentRunner:
    """Runs an isolated, bounded subagent turn and returns only its final summary."""

    def __init__(
        self,
        client: Any,
        executor: SandboxExecutor,
        *,
        hooks: HookManager | None = None,
        model: str = "role:subagent",
        max_rounds: int = 30,
        read_only: bool = True,
    ) -> None:
        self.client = client
        self.executor = executor
        self.hooks = hooks
        self.model = model
        self.max_rounds = max_rounds
        self.read_only = read_only
        self.registry = self._build_registry()

    def _build_registry(self) -> ToolRegistry:
        reg = ToolRegistry()
        reg.register(
            {
                "name": "read_file",
                "description": "Read UTF-8 file contents.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "limit": {"type": "integer"},
                        "offset": {"type": "integer"},
                    },
                    "required": ["path"],
                },
            },
            self.executor.run_read,
        )
        reg.register(
            {
                "name": "glob",
                "description": "Find files matching a glob pattern; ** matches recursively.",
                "input_schema": {
                    "type": "object",
                    "properties": {"pattern": {"type": "string"}},
                    "required": ["pattern"],
                },
            },
            self.executor.run_glob,
        )
        if not self.read_only:
            reg.register_builtin_tools(self.executor)
        return reg

    def run(self, description: str) -> str:
        """Execute the subagent loop for a focused task and return its final text."""
        workdir: Path = self.executor.workdir
        mode_hint = (
            "You have read-only tools for codebase exploration."
            if self.read_only
            else "You may inspect and modify files inside the workspace."
        )
        system = (
            f"You are a coding subagent at {workdir}. "
            f"Environment: {ENVIRONMENT_PROMPT}. {mode_hint} "
            "Complete the task, then return a concise final summary. "
            "Do not spawn more agents."
        )
        messages: list[dict[str, Any]] = [{"role": "user", "content": description}]
        tools = self.registry.schemas()

        for _ in range(self.max_rounds):
            response = self.client.messages.create(
                model=self.model,
                system=system,
                messages=messages,
                tools=tools,
                max_tokens=4096,
            )
            messages.append({"role": "assistant", "content": response.content})

            tool_blocks = [
                b for b in response.content if block_type(b) == "tool_use"
            ]
            if not tool_blocks:
                break

            results: list[dict[str, Any]] = []
            for block in tool_blocks:
                blocked = (
                    self.hooks.trigger("PreToolUse", block)
                    if self.hooks is not None
                    else None
                )
                if blocked is not None:
                    output = str(blocked)
                else:
                    name = str(block_value(block, "name", ""))
                    args = block_value(block, "input", {}) or {}
                    output = self.registry.dispatch(name, args)
                    if self.hooks is not None:
                        self.hooks.trigger("PostToolUse", block, output)
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block_value(block, "id"),
                        "content": str(output),
                    }
                )
            messages.append({"role": "user", "content": results})

        for msg in reversed(messages):
            if msg.get("role") == "assistant":
                text = extract_text(msg.get("content", ""))
                if text:
                    return text
        return "Subagent finished without a text summary."

    def tool_schema(self) -> dict[str, Any]:
        """Return the model-facing schema for the subagent `task` tool."""
        return {
            "name": "task",
            "description": "Launch a focused isolated subagent. Returns only its final summary.",
            "input_schema": {
                "type": "object",
                "properties": {"description": {"type": "string"}},
                "required": ["description"],
            },
        }