from __future__ import annotations

import hashlib
import os
import re
import secrets
import threading
from contextlib import contextmanager
from pathlib import Path
from collections.abc import Generator
from typing import Any

from config import settings

try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt

WORKFLOW_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RUN_ID_RE = re.compile(r"^wf_[A-Za-z0-9][A-Za-z0-9._-]{0,63}_[0-9a-f]{16}$")


class WorkflowInputError(Exception):
    """Raised on invalid workflow definitions, metadata, schema output, or runtime limits."""


def stable_hash(text: str) -> int:
    """Return a process-stable integer hash so resume keys match across runs."""
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16)


def create_run_id(meta: dict[str, Any]) -> str:
    """Generate a unique workflow run identifier from workflow metadata."""
    return f"wf_{meta['name']}_{secrets.token_hex(8)}"


def create_task_id(run_id: str) -> str:
    """Derive the local workflow task identifier from a run_id."""
    return f"local_workflow_{run_id}"


def validate_run_id(run_id: Any) -> str:
    """Ensure run_id matches the strict workflow run identifier pattern."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise WorkflowInputError("invalid workflow runId")
    return run_id


def validate_meta(meta: Any) -> dict[str, Any]:
    """Validate workflow name, description, and optional phases before launch."""
    if not isinstance(meta, dict):
        raise WorkflowInputError("meta must be an object literal")
    if not meta.get("name") or not meta.get("description"):
        raise WorkflowInputError("meta requires `name` and `description`")
    if not isinstance(meta["name"], str) or not WORKFLOW_NAME_RE.fullmatch(meta["name"]):
        raise WorkflowInputError(
            "meta.name must be a 1-64 character slug using letters, numbers, '.', '_', or '-'"
        )
    if not isinstance(meta["description"], str):
        raise WorkflowInputError("meta.description must be a string")
    if "phases" in meta:
        if not isinstance(meta["phases"], list) or not all(
            isinstance(phase, str) and phase for phase in meta["phases"]
        ):
            raise WorkflowInputError("meta.phases must be a list of non-empty strings")
    return meta


def check_permission(meta: dict[str, Any], policy: dict[str, Any] | None = None) -> str:
    """Apply allow/deny gate before launching a workflow."""
    policy = policy or {}
    if meta["name"] in policy.get("deny", []):
        raise WorkflowInputError(f"workflow '{meta['name']}' denied by settings")
    return "allow"


class RunLockManager:
    """Coordinates run_id reservation and cross-thread / cross-process exclusive run locks."""

    def __init__(self, store: Path | None = None) -> None:
        self.store = (store or settings.runtime_dir).resolve()
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def reserve_run_id(self, meta: dict[str, Any]) -> str:
        """Atomically reserve a fresh run_id snapshot file before execution starts."""
        self.store.mkdir(parents=True, exist_ok=True)
        for _ in range(32):
            run_id = validate_run_id(create_run_id(meta))
            snapshot_path = self.store / f"{run_id}.json"
            try:
                fd = os.open(snapshot_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                continue
            os.close(fd)
            return run_id
        raise WorkflowInputError("could not allocate a unique workflow runId")

    @contextmanager
    def acquire(self, run_id: str) -> Generator[None, None, None]:
        """Hold an exclusive non-blocking lock for a workflow run across threads and processes."""
        with self._guard:
            local_lock = self._locks.setdefault(run_id, threading.Lock())
        if not local_lock.acquire(blocking=False):
            raise WorkflowInputError(f"workflow run {run_id} is already active")

        handle = None
        file_locked = False
        try:
            self.store.mkdir(parents=True, exist_ok=True)
            handle = (self.store / f"{run_id}.lock").open("a+", encoding="utf-8")
            try:
                if fcntl is not None:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                file_locked = True
            except (BlockingIOError, OSError) as exc:
                raise WorkflowInputError(
                    f"workflow run {run_id} is already active"
                ) from exc
            yield
        finally:
            if handle is not None:
                try:
                    if file_locked:
                        if fcntl is not None:
                            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                        else:
                            handle.seek(0)
                            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                finally:
                    handle.close()
            local_lock.release()
            with self._guard:
                if not local_lock.locked() and self._locks.get(run_id) is local_lock:
                    self._locks.pop(run_id, None)