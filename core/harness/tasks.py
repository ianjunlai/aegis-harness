from __future__ import annotations

import json
import os
import re
import secrets
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt

TASK_ID_PATTERN = re.compile(r"^task_[0-9a-f]{8}$")
TaskChangeCallback = Callable[[list[dict[str, Any]]], None]


@dataclass
class Task:
    """Durable file-backed task node participating in the Task DAG."""

    id: str
    subject: str
    description: str
    status: str
    owner: str | None
    blockedBy: list[str]
    worktree: str | None = None


class TaskGraphManager:
    """Manages persistent task records, dependency edges, cycle checks, and ownership."""

    def __init__(
        self,
        workdir: Path,
        *,
        tasks_dir: Path | None = None,
        on_change: TaskChangeCallback | None = None,
    ) -> None:
        self.workdir = workdir.resolve()
        self.tasks_dir = (tasks_dir or (self.workdir / ".tasks")).resolve()
        self.lock_path = self.tasks_dir / ".lock"
        self.on_change = on_change
        self._lock = threading.RLock()
        self._local = threading.local()

    @contextmanager
    def store_lock(self) -> Generator[None, None, None]:
        """Serialize task mutations across threads and host processes."""
        with self._lock:
            depth = getattr(self._local, "depth", 0)
            if depth == 0:
                self.tasks_dir.mkdir(parents=True, exist_ok=True)
                handle = self.lock_path.open("a+", encoding="utf-8")
                if fcntl is not None:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                else:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                self._local.handle = handle
            self._local.depth = depth + 1
            try:
                yield
            finally:
                self._local.depth -= 1
                if self._local.depth == 0:
                    handle = self._local.handle
                    try:
                        if fcntl is not None:
                            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                        else:
                            handle.seek(0)
                            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    finally:
                        handle.close()
                        del self._local.handle

    def _task_path(self, task_id: str) -> Path:
        if not isinstance(task_id, str) or not TASK_ID_PATTERN.fullmatch(task_id):
            raise ValueError(f"Invalid task ID: {task_id!r}")
        path = (self.tasks_dir / f"{task_id}.json").resolve()
        if (
            not self.tasks_dir.is_relative_to(self.workdir)
            or not path.is_relative_to(self.tasks_dir)
        ):
            raise ValueError(f"Invalid task ID: {task_id!r}")
        return path

    def _emit_change(self) -> None:
        if self.on_change is not None:
            self.on_change([asdict(t) for t in self.list_tasks()])

    def create_task(self, subject: str, description: str = "") -> Task:
        """Allocate a unique task ID and persist a new pending task node."""
        clean_subject = subject.strip()
        if not clean_subject:
            raise ValueError("Task subject cannot be empty")
        with self.store_lock():
            for _ in range(100):
                task = Task(
                    id=f"task_{secrets.token_hex(4)}",
                    subject=clean_subject,
                    description=description,
                    status="pending",
                    owner=None,
                    blockedBy=[],
                )
                try:
                    with self._task_path(task.id).open("x", encoding="utf-8") as handle:
                        json.dump(asdict(task), handle, indent=2)
                    self._emit_change()
                    return task
                except FileExistsError:
                    continue
        raise RuntimeError("Could not allocate a unique task ID")

    def _task_depends_on(self, task_id: str, target_id: str) -> bool:
        """Return True if task_id transitively depends on target_id."""
        pending = [task_id]
        visited: set[str] = set()
        while pending:
            current = pending.pop()
            if current == target_id:
                return True
            if current in visited:
                continue
            visited.add(current)
            pending.extend(self.load_task(current).blockedBy)
        return False

    def update_task(self, task_id: str, addBlockedBy: list[str]) -> Task:
        """Attach validated acyclic dependency edges to a pending, unowned task."""
        if not isinstance(addBlockedBy, list):
            raise ValueError("addBlockedBy must be a list of task IDs")
        with self.store_lock():
            task = self.load_task(task_id)
            if task.status != "pending" or task.owner is not None:
                raise ValueError(
                    f"Task {task_id} dependencies can only be updated while "
                    "pending and unowned"
                )
            dependencies = list(dict.fromkeys(addBlockedBy))
            for dependency in dependencies:
                if dependency == task_id:
                    raise ValueError("Task cannot depend on itself")
                if not self._task_path(dependency).is_file():
                    raise ValueError(f"Dependency not found: {dependency}")
                if dependency not in task.blockedBy and self._task_depends_on(
                    dependency, task_id
                ):
                    raise ValueError(
                        f"Dependency cycle detected: {task_id} -> {dependency}"
                    )
            task.blockedBy.extend(
                dep for dep in dependencies if dep not in task.blockedBy
            )
            self.save_task(task)
            self._emit_change()
            return task

    def save_task(self, task: Task) -> None:
        """Atomically persist an updated Task record."""
        with self.store_lock():
            path = self._task_path(task.id)
            temporary = path.with_name(
                f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            try:
                temporary.write_text(
                    json.dumps(asdict(task), indent=2), encoding="utf-8"
                )
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)

    def load_task(self, task_id: str) -> Task:
        """Load and validate a Task record by ID."""
        with self._lock:
            data = json.loads(self._task_path(task_id).read_text(encoding="utf-8"))
            task = Task(**data)
            if task.id != task_id:
                raise ValueError(f"Task file ID does not match {task_id}")
            if task.status not in {"pending", "in_progress", "completed"}:
                raise ValueError(f"Invalid task status: {task.status}")
            return task

    def list_tasks(self) -> list[Task]:
        """Return all persisted Task nodes sorted by ID."""
        with self._lock:
            if not self.tasks_dir.exists():
                return []
            if not self.tasks_dir.is_relative_to(self.workdir):
                raise ValueError("Tasks directory escapes workspace")
            return [
                self.load_task(path.stem)
                for path in sorted(self.tasks_dir.glob("task_*.json"))
            ]

    def can_start(self, task_id: str) -> bool:
        """Return True if every dependency in blockedBy exists and is completed."""
        task = self.load_task(task_id)
        for dep_id in task.blockedBy:
            try:
                dep_path = self._task_path(dep_id)
            except ValueError:
                return False
            if not dep_path.exists():
                return False
            if self.load_task(dep_id).status != "completed":
                return False
        return True

    def _incomplete_dependencies(self, task: Task) -> list[str]:
        incomplete: list[str] = []
        for dep_id in task.blockedBy:
            try:
                dep_path = self._task_path(dep_id)
            except ValueError:
                incomplete.append(dep_id)
                continue
            if not dep_path.exists() or self.load_task(dep_id).status != "completed":
                incomplete.append(dep_id)
        return incomplete

    def _owner_in_progress(self, owner: str) -> Task | None:
        return next(
            (
                t
                for t in self.list_tasks()
                if t.status == "in_progress" and t.owner == owner
            ),
            None,
        )

    def claim_task(self, task_id: str, owner: str = "agent") -> str:
        """Atomically claim a ready pending task for owner."""
        with self.store_lock():
            task = self.load_task(task_id)
            if task.status != "pending":
                return f"Task {task_id} is {task.status}, cannot claim"
            if task.owner:
                return f"Task {task_id} is already owned by {task.owner}"
            current = self._owner_in_progress(owner)
            if current:
                return (
                    f"Owner {owner} must complete {current.id} before "
                    "claiming another task"
                )
            if not self.can_start(task_id):
                return f"Blocked by: {self._incomplete_dependencies(task)}"
            task.owner = owner
            task.status = "in_progress"
            self.save_task(task)
            self._emit_change()
        return f"Claimed {task.id} ({task.subject})"

    def complete_task(self, task_id: str, owner: str = "agent") -> str:
        """Mark an owned in-progress task as completed and report newly unblocked tasks."""
        with self.store_lock():
            task = self.load_task(task_id)
            if task.status != "in_progress":
                return f"Task {task_id} is {task.status}, cannot complete"
            if task.owner != owner:
                return (
                    f"Task {task_id} is owned by {task.owner}, "
                    f"not {owner}; cannot complete"
                )
            task.status = "completed"
            self.save_task(task)
            unblocked = [
                t.subject
                for t in self.list_tasks()
                if t.status == "pending" and t.blockedBy and self.can_start(t.id)
            ]
            self._emit_change()
        msg = f"Completed {task.id} ({task.subject})"
        if unblocked:
            msg += f"\nUnblocked: {', '.join(unblocked)}"
        return msg

    def render_summary(self) -> str:
        """Render a concise text summary of all tasks for tool responses and prompts."""
        tasks = self.list_tasks()
        if not tasks:
            return "No tasks."
        return "\n".join(
            f"  {t.id}: {t.subject} [{t.status}]"
            + (f" (blockedBy: {', '.join(t.blockedBy)})" if t.blockedBy else "")
            for t in tasks
        )

    def register_tools(self, registry: Any) -> None:
        """Register Task DAG tools into a ToolRegistry."""
        registry.register(
            {
                "name": "create_task",
                "description": "Create a task and return its runtime-generated ID.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "subject": {"type": "string"},
                        "description": {"type": "string"},
                    },
                    "required": ["subject"],
                    "additionalProperties": False,
                },
            },
            lambda subject, description="": (
                lambda t: f"Created {t.id}: {t.subject}"
            )(self.create_task(subject, description)),
        )
        registry.register(
            {
                "name": "update_task",
                "description": "Add dependencies using IDs returned by create_task.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "task_id": {
                            "type": "string",
                            "pattern": "^task_[0-9a-f]{8}$",
                        },
                        "addBlockedBy": {
                            "type": "array",
                            "items": {
                                "type": "string",
                                "pattern": "^task_[0-9a-f]{8}$",
                            },
                            "minItems": 1,
                        },
                    },
                    "required": ["task_id", "addBlockedBy"],
                    "additionalProperties": False,
                },
            },
            self._tool_update_task,
        )
        registry.register(
            {
                "name": "list_tasks",
                "description": "List all tasks in the Task DAG.",
                "input_schema": {"type": "object", "properties": {}, "required": []},
            },
            self.render_summary,
        )
        registry.register(
            {
                "name": "get_task",
                "description": "Get full JSON details for a task.",
                "input_schema": {
                    "type": "object",
                    "properties": {"task_id": {"type": "string"}},
                    "required": ["task_id"],
                },
            },
            self._tool_get_task,
        )
        registry.register(
            {
                "name": "claim_task",
                "description": "Claim a ready pending task.",
                "input_schema": {
                    "type": "object",
                    "properties": {"task_id": {"type": "string"}},
                    "required": ["task_id"],
                },
            },
            self._tool_claim_task,
        )
        registry.register(
            {
                "name": "complete_task",
                "description": "Mark an in-progress task as completed.",
                "input_schema": {
                    "type": "object",
                    "properties": {"task_id": {"type": "string"}},
                    "required": ["task_id"],
                },
            },
            self._tool_complete_task,
        )

    def _tool_update_task(self, task_id: str, addBlockedBy: list[str]) -> str:
        try:
            task = self.update_task(task_id, addBlockedBy)
        except (ValueError, FileNotFoundError) as exc:
            return f"Error: {exc}"
        deps = ", ".join(task.blockedBy) or "(none)"
        return f"Updated {task.id} blockedBy: {deps}"

    def _tool_get_task(self, task_id: str) -> str:
        try:
            return json.dumps(asdict(self.load_task(task_id)), indent=2)
        except (ValueError, FileNotFoundError) as exc:
            return f"Error: {exc}"

    def _tool_claim_task(self, task_id: str) -> str:
        try:
            return self.claim_task(task_id, owner="agent")
        except (ValueError, FileNotFoundError) as exc:
            return f"Error: {exc}"

    def _tool_complete_task(self, task_id: str) -> str:
        try:
            return self.complete_task(task_id, owner="agent")
        except (ValueError, FileNotFoundError) as exc:
            return f"Error: {exc}"