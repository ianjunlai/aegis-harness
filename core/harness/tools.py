from __future__ import annotations

import glob as glob_module
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from config import settings

ToolHandler = Callable[..., Any]


def stop_process_group(process: subprocess.Popen[str]) -> None:
    """Terminate a shell process and its children across Windows and POSIX hosts."""
    if os.name == "nt":
        for stop in (process.terminate, process.kill):
            if process.poll() is not None:
                return
            try:
                stop()
            except OSError:
                return
            try:
                process.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                continue
        return

    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        try:
            os.killpg(process.pid, sig)
        except (ProcessLookupError, OSError):
            return
        time.sleep(0.05)


class SandboxExecutor:
    """Executes workspace-scoped filesystem and shell operations safely."""

    def __init__(
        self,
        workdir: Path,
        *,
        bash_timeout: int | None = None,
        max_read_lines: int | None = None,
        max_glob_results: int | None = None,
    ) -> None:
        self.workdir = workdir.resolve()
        self.bash_timeout = bash_timeout or settings.bash_timeout_seconds
        self.max_read_lines = max_read_lines or settings.max_file_read_lines
        self.max_glob_results = max_glob_results or settings.max_glob_results
        self._processes: set[subprocess.Popen[str]] = set()
        self._proc_lock = threading.RLock()

    def safe_path(self, path: str, cwd: Path | None = None) -> Path:
        """Resolve a relative path and ensure it stays within the active workspace."""
        base = (cwd or self.workdir).resolve()
        resolved = (base / path).resolve()
        if not resolved.is_relative_to(base):
            raise ValueError(f"Path escapes workspace: {path}")
        return resolved

    def run_bash_process(
        self,
        command: str,
        cwd: Path | None = None,
    ) -> tuple[str, int | None]:
        """Run a shell command with timeout and return (combined_output, exit_code)."""
        process: subprocess.Popen[str] | None = None
        try:
            popen_kwargs: dict[str, Any] = (
                {} if os.name == "nt" else {"start_new_session": True}
            )
            process = subprocess.Popen(
                command,
                shell=True,
                cwd=cwd or self.workdir,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                **popen_kwargs,
            )
            with self._proc_lock:
                self._processes.add(process)
            stdout, stderr = process.communicate(timeout=self.bash_timeout)
            output = (stdout + stderr).strip()
            bounded = output[:50000] if output else "(no output)"
            return bounded, process.returncode
        except subprocess.TimeoutExpired:
            return f"Error: Timeout ({self.bash_timeout}s)", None
        except OSError as exc:
            return f"Error: {type(exc).__name__}: {exc}", None
        finally:
            if process is not None:
                stop_process_group(process)
                try:
                    process.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    pass
                with self._proc_lock:
                    self._processes.discard(process)

    def stop_all_processes(self) -> None:
        """Terminate all tracked child shell processes."""
        with self._proc_lock:
            active = list(self._processes)
        for process in active:
            stop_process_group(process)

    @staticmethod
    def format_bash_result(output: str, exit_code: int | None) -> str:
        """Format shell output with explicit exit_code so evaluators can verify results."""
        if exit_code is None:
            return output
        return f"exit_code={exit_code}\n{output}"

    def run_bash(
        self,
        command: str,
        cwd: Path | None = None,
        run_in_background: bool = False,
    ) -> str:
        """Execute a foreground shell command inside the workspace."""
        del run_in_background
        output, exit_code = self.run_bash_process(command, cwd=cwd)
        return self.format_bash_result(output, exit_code)

    def run_read(
        self,
        path: str,
        limit: int | None = None,
        offset: int = 0,
        cwd: Path | None = None,
    ) -> str:
        """Read UTF-8 text lines from a workspace file with optional offset and limit."""
        try:
            file_path = self.safe_path(path, cwd=cwd)
            lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
            start = max(int(offset or 0), 0)
            sliced = lines[start:]
            effective_limit = (
                min(int(limit), self.max_read_lines)
                if limit is not None
                else self.max_read_lines
            )
            if effective_limit < len(sliced):
                sliced = sliced[:effective_limit] + [
                    f"... ({len(sliced) - effective_limit} more lines)"
                ]
            return "\n".join(sliced)
        except Exception as exc:
            return f"Error: {exc}"

    def run_write(
        self,
        path: str,
        content: str,
        cwd: Path | None = None,
    ) -> str:
        """Write UTF-8 text to a workspace file, creating parent directories as needed."""
        try:
            file_path = self.safe_path(path, cwd=cwd)
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")
            return f"Wrote {len(content)} bytes to {path}"
        except Exception as exc:
            return f"Error: {exc}"

    def run_edit(
        self,
        path: str,
        old_text: str,
        new_text: str,
        cwd: Path | None = None,
    ) -> str:
        """Replace the first exact occurrence of old_text with new_text in a workspace file."""
        try:
            file_path = self.safe_path(path, cwd=cwd)
            text = file_path.read_text(encoding="utf-8")
            if old_text not in text:
                return f"Error: text not found in {path}"
            file_path.write_text(text.replace(old_text, new_text, 1), encoding="utf-8")
            return f"Edited {path}"
        except Exception as exc:
            return f"Error: {exc}"

    def run_glob(self, pattern: str, cwd: Path | None = None) -> str:
        """List workspace files matching a recursive glob pattern."""
        try:
            base = (cwd or self.workdir).resolve()
            matches = sorted(
                {
                    match
                    for match in glob_module.glob(
                        pattern, root_dir=base, recursive=True
                    )
                    if (base / match).resolve().is_relative_to(base)
                }
            )
            shown = matches[: self.max_glob_results]
            if len(matches) > self.max_glob_results:
                shown.append("... (more matches omitted; narrow the pattern)")
            return "\n".join(shown) if shown else "(no matches)"
        except Exception as exc:
            return f"Error: {exc}"


class ToolRegistry:
    """Registry pairing model-facing JSON tool schemas with Python execution handlers."""

    def __init__(self) -> None:
        self._schemas: dict[str, dict[str, Any]] = {}
        self._handlers: dict[str, ToolHandler] = {}

    def register(self, schema: dict[str, Any], handler: ToolHandler) -> None:
        """Register or replace a tool definition and its handler."""
        name = schema.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError("Tool schema must define a non-empty 'name'")
        self._schemas[name] = schema
        self._handlers[name] = handler

    def unregister(self, name: str) -> None:
        """Remove a registered tool by name if present."""
        self._schemas.pop(name, None)
        self._handlers.pop(name, None)

    def has(self, name: str) -> bool:
        """Return True if a tool is registered under the given name."""
        return name in self._handlers

    def schemas(self) -> list[dict[str, Any]]:
        """Return all registered tool schemas in insertion order."""
        return list(self._schemas.values())

    def dispatch(self, name: str, args: dict[str, Any] | None = None) -> str:
        """Invoke a registered tool handler and normalize exceptions to error strings."""
        handler = self._handlers.get(name)
        if handler is None:
            return f"Unknown tool: {name}"
        try:
            return str(handler(**(args or {})))
        except Exception as exc:
            return f"Error: {type(exc).__name__}: {exc}"

    def register_builtin_tools(self, executor: SandboxExecutor) -> None:
        """Register the 5 foundational filesystem and shell tools backed by SandboxExecutor."""
        self.register(
            {
                "name": "bash",
                "description": "Run a shell command inside the workspace.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string"},
                        "run_in_background": {"type": "boolean"},
                    },
                    "required": ["command"],
                },
            },
            executor.run_bash,
        )
        self.register(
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
            executor.run_read,
        )
        self.register(
            {
                "name": "write_file",
                "description": "Write UTF-8 content to a file.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
            executor.run_write,
        )
        self.register(
            {
                "name": "edit_file",
                "description": "Replace exact text in a file once.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "old_text": {"type": "string"},
                        "new_text": {"type": "string"},
                    },
                    "required": ["path", "old_text", "new_text"],
                },
            },
            executor.run_edit,
        )
        self.register(
            {
                "name": "glob",
                "description": "Find files matching a glob pattern; ** matches recursively.",
                "input_schema": {
                    "type": "object",
                    "properties": {"pattern": {"type": "string"}},
                    "required": ["pattern"],
                },
            },
            executor.run_glob,
        )