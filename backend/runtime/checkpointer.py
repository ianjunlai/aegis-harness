from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from backend.router.models import TextBlock, ToolUseBlock
from config import settings


def serialize_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert conversation messages containing SDK/router dataclasses into JSON-safe dicts."""
    normalized: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            blocks: list[Any] = []
            for item in content:
                if isinstance(item, TextBlock):
                    blocks.append({"type": "text", "text": item.text})
                elif isinstance(item, ToolUseBlock):
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": item.id,
                            "name": item.name,
                            "input": item.input,
                        }
                    )
                elif hasattr(item, "type"):
                    btype = getattr(item, "type")
                    if btype == "text":
                        blocks.append(
                            {"type": "text", "text": str(getattr(item, "text", ""))}
                        )
                    elif btype == "tool_use":
                        blocks.append(
                            {
                                "type": "tool_use",
                                "id": str(getattr(item, "id", "")),
                                "name": str(getattr(item, "name", "")),
                                "input": dict(getattr(item, "input", {}) or {}),
                            }
                        )
                    else:
                        blocks.append(str(item))
                else:
                    blocks.append(item)
            normalized.append({"role": msg["role"], "content": blocks})
        else:
            normalized.append({"role": msg["role"], "content": content})
    return normalized


class SessionCheckpointer:
    """SQLite-backed checkpointer persisting session transcripts, goal events, and ledgers."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = (db_path or settings.db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        """Create the runs checkpoint table if it does not already exist."""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    workdir TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    status TEXT NOT NULL,
                    plan_mode INTEGER NOT NULL DEFAULT 0,
                    goal_condition TEXT,
                    messages_json TEXT NOT NULL,
                    goal_events_json TEXT NOT NULL,
                    ledger_json TEXT NOT NULL,
                    result_text TEXT NOT NULL DEFAULT '',
                    result_reason TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )

    def save_snapshot(
        self,
        *,
        run_id: str,
        workdir: Path,
        prompt: str,
        status: str,
        plan_mode: bool,
        goal_condition: str | None,
        messages: list[dict[str, Any]],
        goal_events: list[dict[str, Any]],
        ledger: dict[str, Any],
        result_text: str = "",
        result_reason: str = "",
    ) -> None:
        """Insert or update a complete run checkpoint atomically."""
        now = time.time()
        safe_messages = serialize_messages(messages)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, workdir, prompt, status, plan_mode, goal_condition,
                    messages_json, goal_events_json, ledger_json,
                    result_text, result_reason, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    plan_mode = excluded.plan_mode,
                    goal_condition = excluded.goal_condition,
                    messages_json = excluded.messages_json,
                    goal_events_json = excluded.goal_events_json,
                    ledger_json = excluded.ledger_json,
                    result_text = excluded.result_text,
                    result_reason = excluded.result_reason,
                    updated_at = excluded.updated_at
                """,
                (
                    run_id,
                    str(workdir.resolve()),
                    prompt,
                    status,
                    1 if plan_mode else 0,
                    goal_condition,
                    json.dumps(safe_messages, ensure_ascii=False, default=str),
                    json.dumps(goal_events, ensure_ascii=False, default=str),
                    json.dumps(ledger, ensure_ascii=False, default=str),
                    result_text,
                    result_reason,
                    now,
                    now,
                ),
            )

    def load_snapshot(self, run_id: str) -> dict[str, Any] | None:
        """Load a persisted run snapshot dictionary by run_id."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                return None
            return self._row_to_dict(row)

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return recent run metadata summaries ordered by most recently updated."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT run_id, workdir, prompt, status, plan_mode, goal_condition,
                       result_reason, created_at, updated_at
                FROM runs
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                {
                    "run_id": r["run_id"],
                    "workdir": r["workdir"],
                    "prompt": r["prompt"],
                    "status": r["status"],
                    "plan_mode": bool(r["plan_mode"]),
                    "goal_condition": r["goal_condition"],
                    "result_reason": r["result_reason"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "run_id": row["run_id"],
            "workdir": row["workdir"],
            "prompt": row["prompt"],
            "status": row["status"],
            "plan_mode": bool(row["plan_mode"]),
            "goal_condition": row["goal_condition"],
            "messages": json.loads(row["messages_json"]),
            "goal_events": json.loads(row["goal_events_json"]),
            "ledger": json.loads(row["ledger_json"]),
            "result_text": row["result_text"],
            "result_reason": row["result_reason"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }