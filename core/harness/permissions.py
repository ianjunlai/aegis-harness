from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from config import settings
from core.goal.transcript import block_value

# Matches standalone rm/del commands across shell separators
DESTRUCTIVE_COMMAND_WORD = re.compile(
    r"(?i)(?:^|[;&|()\n])\s*(?:rm|del)(?=\s|$|[;&|()])"
)

MUTATING_TOOLS = {"bash", "write_file", "edit_file"}
PATH_TOOLS = {"read_file", "write_file", "edit_file"}

# Signature: (tool_name, arguments, reason) -> bool (True = approved)
ApprovalCallback = Callable[[str, dict[str, Any], str], bool]


def contains_destructive_command(command: str) -> bool:
    """Return True if a shell command contains a destructive delete verb."""
    return bool(DESTRUCTIVE_COMMAND_WORD.search(command))


class PermissionGuard:
    """PreToolUse guard enforcing deny lists, workspace bounds, Plan Mode, and approval hooks."""

    def __init__(
        self,
        workdir: Path,
        *,
        deny_commands: list[str] | None = None,
        confirm_commands: list[str] | None = None,
        plan_mode: bool = False,
        approval_callback: ApprovalCallback | None = None,
    ) -> None:
        self.workdir = workdir.resolve()
        self.deny_commands = (
            list(settings.deny_commands) if deny_commands is None else list(deny_commands)
        )
        self.confirm_commands = (
            list(settings.confirm_commands)
            if confirm_commands is None
            else list(confirm_commands)
        )
        self.plan_mode = plan_mode
        self.plan_approved = not plan_mode
        self.approval_callback = approval_callback

    def set_plan_mode(self, enabled: bool) -> None:
        """Toggle Plan Mode; enabling resets approval until a plan is explicitly approved."""
        self.plan_mode = enabled
        self.plan_approved = not enabled

    def approve_plan(self) -> None:
        """Unlock mutating tools after the user or reviewer approves the execution plan."""
        self.plan_approved = True

    def check(self, block: Any, cwd: Path | None = None) -> str | None:
        """Inspect a tool_use block and return a denial reason string or None if allowed."""
        name = str(block_value(block, "name", ""))
        arguments = block_value(block, "input", {}) or {}
        if not isinstance(arguments, dict):
            return "Permission denied: tool arguments must be an object"

        # Enforce Plan Mode write gate before any mutating tool runs
        if self.plan_mode and not self.plan_approved and name in MUTATING_TOOLS:
            return (
                "Permission denied: Plan Mode is active. Submit a plan and "
                "obtain approval before running bash, write_file, or edit_file."
            )

        if name == "bash":
            command = arguments.get("command", "")
            if not isinstance(command, str):
                return "Permission denied: shell command must be a string"
            for pattern in self.deny_commands:
                if pattern in command:
                    return f"Permission denied: '{pattern}' is on the deny list"

            needs_confirm = contains_destructive_command(command) or any(
                pattern in command for pattern in self.confirm_commands
            )
            if needs_confirm:
                reason = f"High-risk shell command requires confirmation: {command}"
                if self.approval_callback is None:
                    return f"Permission denied: {reason}"
                if not self.approval_callback(name, arguments, reason):
                    return "Permission denied by user"

        if name in PATH_TOOLS:
            raw_path = arguments.get("path", "")
            if not isinstance(raw_path, str):
                return "Permission denied: path must be a string"
            base = (cwd or self.workdir).resolve()
            resolved = (base / raw_path).resolve()
            if not resolved.is_relative_to(base):
                return "Permission denied: path is outside the workspace"

        return None