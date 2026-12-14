from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from config import settings
from core.workflow.locks import WorkflowInputError, stable_hash

# Sentinel value indicating a journal cache miss
MISS = object()


class SimpleJsonSchema:
    """Lightweight JSON schema validator backing agent({schema}) outputs."""

    def __init__(self, schema: dict[str, Any]) -> None:
        self.schema = schema

    def validate(
        self,
        value: Any,
        schema: dict[str, Any] | None = None,
    ) -> tuple[bool, str | None]:
        """Validate value against schema and return (ok, error_message)."""
        schema = self.schema if schema is None else schema
        if "enum" in schema and value not in schema["enum"]:
            return False, f"expected one of {schema['enum']}"

        expected_type = schema.get("type")
        if expected_type == "object":
            if not isinstance(value, dict):
                return False, "expected object"
            for key in schema.get("required", []):
                if key not in value:
                    return False, f"missing required key '{key}'"
            for key, sub_schema in schema.get("properties", {}).items():
                if key in value:
                    ok, err = self.validate(value[key], sub_schema)
                    if not ok:
                        return False, f"{key}: {err}"
            return True, None

        if expected_type == "array":
            if not isinstance(value, list):
                return False, "expected array"
            items_schema = schema.get("items")
            if items_schema:
                for idx, element in enumerate(value):
                    ok, err = self.validate(element, items_schema)
                    if not ok:
                        return False, f"[{idx}]: {err}"
            return True, None

        if expected_type == "string":
            return (
                isinstance(value, str),
                None if isinstance(value, str) else "expected string",
            )
        if expected_type == "boolean":
            return (
                isinstance(value, bool),
                None if isinstance(value, bool) else "expected boolean",
            )
        if expected_type in ("number", "integer"):
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
            return ok, None if ok else "expected number"
        return True, None


class WorkflowJournal:
    """Append-only <run_id>.journal.jsonl enabling deterministic resume replay."""

    def __init__(
        self,
        run_id: str,
        resume: bool,
        store: Path | None = None,
    ) -> None:
        base_dir = (store or settings.runtime_dir).resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        self.path = base_dir / f"{run_id}.journal.jsonl"
        self.resume = resume
        self.cache: dict[str, Any] = {}

        if resume:
            if not self.path.exists():
                raise WorkflowInputError(f"resume journal not found for {run_id}")
            for line_number, line in enumerate(
                self.path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    if (
                        not isinstance(rec, dict)
                        or not isinstance(rec.get("key"), str)
                        or "value" not in rec
                    ):
                        raise ValueError("expected key/value record")
                except (json.JSONDecodeError, ValueError) as exc:
                    raise WorkflowInputError(
                        f"invalid resume journal record at line {line_number}"
                    ) from exc
                self.cache[rec["key"]] = rec["value"]
            self._file = self.path.open("a", encoding="utf-8")
        else:
            # Fresh run truncates any existing file
            self._file = self.path.open("w", encoding="utf-8")

    def key(
        self,
        kind: str,
        label: str,
        prompt: str,
        schema: dict[str, Any] | None,
    ) -> str:
        """Compute an order-independent semantic fingerprint for a workflow step."""
        basis = f"{kind}|{label}|{prompt}|{json.dumps(schema, sort_keys=True)}"
        return f"{kind}-{stable_hash(basis) % 10**10:010d}"

    def cached(self, key: str) -> Any:
        """Return cached value or MISS sentinel."""
        return self.cache.get(key, MISS)

    def record(self, key: str, value: Any) -> None:
        """Append a completed step result to disk and update the in-memory cache."""
        self._file.write(json.dumps({"key": key, "value": value}) + "\n")
        self._file.flush()
        self.cache[key] = value

    def close(self) -> None:
        """Close the underlying journal file handle."""
        self._file.close()


class Budget:
    """Hard token budget guard that raises before overspending."""

    def __init__(self, total: int | None = None) -> None:
        self.total = total
        self._spent = 0

    def add(self, tokens: int) -> None:
        """Add consumed tokens and raise if the budget would be exceeded."""
        if self.total is not None and self._spent + tokens > self.total:
            raise WorkflowInputError(
                f"token budget exceeded ({self._spent + tokens} > {self.total})"
            )
        self._spent += tokens

    def spent(self) -> int:
        """Return total tokens spent so far."""
        return self._spent

    def remaining(self) -> float | int:
        """Return remaining token budget or infinity when unbounded."""
        return float("inf") if self.total is None else max(0, self.total - self._spent)