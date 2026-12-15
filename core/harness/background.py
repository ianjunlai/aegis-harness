from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from core.goal.transcript import block_value
from core.harness.hooks import HookManager
from core.harness.tools import SandboxExecutor


class BackgroundRunner:
    """Executes non-blocking background shell commands and queues completion notifications."""

    def __init__(
        self,
        executor: SandboxExecutor,
        hooks: HookManager | None = None,
    ) -> None:
        self.executor = executor
        self.hooks = hooks
        self._lock = threading.Lock()
        self._counter = 0
        self._tasks: dict[str, dict[str, Any]] = {}
        self._results: dict[str, str] = {}
        self._threads: dict[str, threading.Thread] = {}

    @staticmethod
    def should_run_background(tool_name: str, tool_input: dict[str, Any]) -> bool:
        """Return True when a bash tool call explicitly requests background execution."""
        return tool_name == "bash" and tool_input.get("run_in_background") is True

    def start(self, block: Any, cwd: Path | None = None) -> str:
        """Spawn a daemon thread for a background bash command and return its bg_id."""
        name = str(block_value(block, "name", ""))
        arguments = block_value(block, "input", {}) or {}
        tool_use_id = str(block_value(block, "id", ""))
        command = str(arguments.get("command", name))

        with self._lock:
            self._counter += 1
            bg_id = f"bg_{self._counter:04d}"
            self._tasks[bg_id] = {
                "tool_use_id": tool_use_id,
                "command": command,
                "status": "running",
                "cwd": str(cwd or self.executor.workdir),
            }

        def worker() -> None:
            try:
                if name != "bash":
                    raise ValueError("only bash can run in the background")
                output, exit_code = self.executor.run_bash_process(command, cwd=cwd)
                result = self.executor.format_bash_result(output, exit_code)
                status = "completed" if exit_code == 0 else "failed"
            except Exception as exc:
                result = f"Error: {type(exc).__name__}: {exc}"
                status = "failed"

            if self.hooks is not None:
                try:
                    self.hooks.trigger("PostToolUse", block, result)
                except Exception as exc:
                    result = (
                        f"Error: PostToolUse hook failed: "
                        f"{type(exc).__name__}: {exc}\n{result}"
                    )
                    status = "failed"

            with self._lock:
                task = self._tasks.get(bg_id)
                if task is None:
                    return
                task["status"] = status
                self._results[bg_id] = str(result)

        thread = threading.Thread(target=worker, daemon=True)
        try:
            with self._lock:
                self._threads[bg_id] = thread
            thread.start()
        except Exception:
            with self._lock:
                self._tasks.pop(bg_id, None)
                self._results.pop(bg_id, None)
                self._threads.pop(bg_id, None)
            raise
        return bg_id

    def has_running(self) -> bool:
        """Return True while at least one background command is still executing."""
        with self._lock:
            return any(t["status"] == "running" for t in self._tasks.values())

    def has_pending_notifications(self) -> bool:
        """Return True when finished background tasks are waiting to be collected."""
        with self._lock:
            return any(
                t["status"] in {"completed", "failed"} for t in self._tasks.values()
            )

    def collect_notifications(self) -> list[str]:
        """Drain completed/failed background tasks into XML task_notification strings."""
        with self._lock:
            ready = [
                bg_id
                for bg_id, task in self._tasks.items()
                if task["status"] in {"completed", "failed"}
            ]
            completed = [
                (
                    bg_id,
                    self._tasks.pop(bg_id),
                    self._results.pop(bg_id, ""),
                )
                for bg_id in ready
            ]
            for bg_id in ready:
                self._threads.pop(bg_id, None)

        notifications: list[str] = []
        for bg_id, task, output in completed:
            summary = output[:500] if len(output) > 500 else output
            notifications.append(
                "<task_notification>\n"
                f"  <task_id>{bg_id}</task_id>\n"
                f"  <status>{task['status']}</status>\n"
                f"  <command>{task['command']}</command>\n"
                f"  <summary>{summary}</summary>\n"
                "</task_notification>"
            )
        return notifications

    def wait_all(self, timeout: float = 10.0) -> None:
        """Block until all currently active background threads finish or timeout expires."""
        with self._lock:
            threads = list(self._threads.values())
        for thread in threads:
            thread.join(timeout=timeout)