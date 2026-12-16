from __future__ import annotations

import asyncio
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from backend.router import HybridRouterClient, MockProvider
from backend.runtime.checkpointer import SessionCheckpointer
from backend.runtime.event_bus import EventBus, ObservableEventList
from config.settings import Settings, get_settings, load_routing_config
from core.goal import GoalController, PromptGoalEvaluator
from core.harness import (
    HarnessLoop,
    MemoryManager,
    PermissionGuard,
    TaskGraphManager,
)
from core.workflow import AnthropicAgentRunner, WorkflowExecutor


@dataclass
class PendingApproval:
    """Tracks a suspended tool execution waiting for a human approve/deny decision."""

    approval_id: str
    run_id: str
    tool_name: str
    arguments: dict[str, Any]
    reason: str
    event: threading.Event = field(default_factory=threading.Event)
    approved: bool | None = None
    comment: str = ""
    created_at: float = field(default_factory=time.time)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "run_id": self.run_id,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "reason": self.reason,
            "approved": self.approved,
            "comment": self.comment,
            "created_at": self.created_at,
        }


@dataclass
class ManagedRun:
    """In-memory handle for an active or recently completed agent run."""

    run_id: str
    workdir: Path
    prompt: str
    loop: HarnessLoop
    router: HybridRouterClient
    goal: GoalController
    status: str = "pending"
    result_text: str = ""
    result_reason: str = ""
    pending_approvals: dict[str, PendingApproval] = field(default_factory=dict)
    thread: threading.Thread | None = None


class RunOrchestrator:
    """Coordinates multi-engine agent sessions, approvals, checkpointing, and resume."""

    def __init__(
        self,
        *,
        event_bus: EventBus | None = None,
        checkpointer: SessionCheckpointer | None = None,
        settings: Settings | None = None,
        mock_provider_factory: Callable[[], MockProvider] | None = None,
        approval_timeout_seconds: float = 300.0,
    ) -> None:
        self.settings = settings or get_settings()
        self.event_bus = event_bus or EventBus()
        self.checkpointer = checkpointer or SessionCheckpointer(
            db_path=self.settings.db_path
        )
        self.mock_provider_factory = mock_provider_factory or MockProvider
        self.approval_timeout_seconds = approval_timeout_seconds
        self._lock = threading.RLock()
        self._runs: dict[str, ManagedRun] = {}

    def create_run(
        self,
        *,
        prompt: str,
        workdir: Path,
        goal_condition: str | None = None,
        plan_mode: bool = False,
        max_turns: int | None = None,
    ) -> str:
        """Create, persist, and asynchronously launch a new managed agent run."""
        clean_prompt = prompt.strip()
        if not clean_prompt:
            raise ValueError("prompt must not be empty")

        run_id = f"run_{secrets.token_hex(8)}"
        managed = self._build_managed_run(
            run_id=run_id,
            workdir=workdir.resolve(),
            prompt=clean_prompt,
            goal_condition=goal_condition,
            plan_mode=plan_mode,
            max_turns=max_turns,
        )

        with self._lock:
            self._runs[run_id] = managed

        self._persist(managed)
        self._launch_worker(managed, prompt=clean_prompt, is_resume=False)
        return run_id

    def resume_run(
        self,
        run_id: str,
        *,
        follow_up_prompt: str | None = None,
        max_turns: int | None = None,
    ) -> str:
        """Restore a run from SQLite checkpoint and continue execution."""
        snapshot = self.checkpointer.load_snapshot(run_id)
        if snapshot is None:
            raise KeyError(f"Run not found: {run_id}")

        with self._lock:
            existing = self._runs.get(run_id)
            if existing is not None and existing.thread is not None and existing.thread.is_alive():
                raise RuntimeError(f"Run {run_id} is still active")

        workdir = Path(snapshot["workdir"]).resolve()
        managed = self._build_managed_run(
            run_id=run_id,
            workdir=workdir,
            prompt=str(snapshot["prompt"]),
            goal_condition=None,
            plan_mode=bool(snapshot["plan_mode"]),
            max_turns=max_turns,
            restored_messages=list(snapshot["messages"]),
            restored_goal_events=list(snapshot["goal_events"]),
        )

        with self._lock:
            self._runs[run_id] = managed

        self.event_bus.publish(
            run_id,
            {
                "type": "run_resumed",
                "restored_messages": len(managed.loop.messages),
                "goal_active": managed.goal.active is not None,
            },
        )
        self._launch_worker(
            managed,
            prompt=follow_up_prompt,
            is_resume=True,
        )
        return run_id

    def approve(
        self,
        run_id: str,
        approval_id: str,
        approved: bool,
        comment: str = "",
    ) -> dict[str, Any]:
        """Resolve a pending human-in-the-loop approval or unlock Plan Mode."""
        with self._lock:
            managed = self._runs.get(run_id)
            if managed is None:
                raise KeyError(f"Active run not found: {run_id}")

            if approval_id == "plan":
                if approved:
                    managed.loop.permissions.approve_plan()
                self.event_bus.publish(
                    run_id,
                    {
                        "type": "approval_resolved",
                        "approval_id": "plan",
                        "approved": approved,
                        "comment": comment,
                    },
                )
                return {"approval_id": "plan", "approved": approved}

            pending = managed.pending_approvals.get(approval_id)
            if pending is None:
                raise KeyError(f"Approval request not found: {approval_id}")
            pending.approved = approved
            pending.comment = comment
            pending.event.set()

        self.event_bus.publish(
            run_id,
            {
                "type": "approval_resolved",
                "approval_id": approval_id,
                "approved": approved,
                "comment": comment,
            },
        )
        return pending.to_public_dict()

    def update_goal(
        self,
        run_id: str,
        condition: str | None,
    ) -> dict[str, Any]:
        """Set, replace, or clear the active GoalController condition on a run."""
        with self._lock:
            managed = self._runs.get(run_id)
            if managed is None:
                raise KeyError(f"Active run not found: {run_id}")

            if condition is None or not condition.strip():
                msg = managed.goal.clear(reason="cleared via API")
                active_condition = None
            else:
                state = managed.goal.set_goal(
                    condition.strip(),
                    tokens_at_start=managed.loop.total_tokens,
                )
                msg = f"Goal updated: {state.condition}"
                active_condition = state.condition

        self._persist(managed)
        return {
            "run_id": run_id,
            "goal_condition": active_condition,
            "message": msg,
        }

    def get_state(self, run_id: str) -> dict[str, Any] | None:
        """Return a merged live + persisted snapshot for UI hydration or polling."""
        with self._lock:
            managed = self._runs.get(run_id)

        if managed is not None:
            return {
                "run_id": managed.run_id,
                "workdir": str(managed.workdir),
                "prompt": managed.prompt,
                "status": managed.status,
                "plan_mode": managed.loop.permissions.plan_mode,
                "plan_approved": managed.loop.permissions.plan_approved,
                "goal_condition": (
                    managed.goal.active.condition if managed.goal.active else None
                ),
                "goal_status": managed.goal.last_status,
                "tasks": [asdict(t) for t in managed.loop.tasks.list_tasks()],
                "memory_index": managed.loop.memory.read_index(),
                "compaction_count": managed.loop.compactor.compaction_count,
                "ledger": managed.router.ledger.snapshot(),
                "pending_approvals": [
                    p.to_public_dict()
                    for p in managed.pending_approvals.values()
                    if p.approved is None
                ],
                "result_text": managed.result_text,
                "result_reason": managed.result_reason,
                "message_count": len(managed.loop.messages),
            }

        snapshot = self.checkpointer.load_snapshot(run_id)
        if snapshot is None:
            return None

        workdir = Path(snapshot["workdir"])
        tasks = [asdict(t) for t in TaskGraphManager(workdir).list_tasks()]
        memory_index = MemoryManager(workdir).read_index()
        return {
            "run_id": snapshot["run_id"],
            "workdir": snapshot["workdir"],
            "prompt": snapshot["prompt"],
            "status": snapshot["status"],
            "plan_mode": snapshot["plan_mode"],
            "plan_approved": not snapshot["plan_mode"],
            "goal_condition": snapshot["goal_condition"],
            "goal_status": (
                snapshot["goal_events"][-1] if snapshot["goal_events"] else None
            ),
            "tasks": tasks,
            "memory_index": memory_index,
            "compaction_count": 0,
            "ledger": snapshot["ledger"],
            "pending_approvals": [],
            "result_text": snapshot["result_text"],
            "result_reason": snapshot["result_reason"],
            "message_count": len(snapshot["messages"]),
        }

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        """List recent runs from SQLite checkpoint storage."""
        return self.checkpointer.list_runs(limit=limit)

    def wait_for_run(self, run_id: str, timeout: float = 10.0) -> None:
        """Block until the background worker thread for run_id finishes (useful in tests)."""
        with self._lock:
            managed = self._runs.get(run_id)
        if managed is not None and managed.thread is not None:
            managed.thread.join(timeout=timeout)

    def _build_managed_run(
        self,
        *,
        run_id: str,
        workdir: Path,
        prompt: str,
        goal_condition: str | None,
        plan_mode: bool,
        max_turns: int | None,
        restored_messages: list[dict[str, Any]] | None = None,
        restored_goal_events: list[dict[str, Any]] | None = None,
    ) -> ManagedRun:
        def on_route_event(ev: dict[str, Any]) -> None:
            self.event_bus.publish(
                run_id,
                {
                    "type": "metrics_updated",
                    "role": ev.get("role"),
                    "provider": ev.get("provider"),
                    "model": ev.get("model"),
                    "escalated": ev.get("escalated", False),
                    "ledger": ev.get("ledger", {}),
                },
            )

        router = HybridRouterClient(
            settings=self.settings,
            routing_config=load_routing_config(),
            mock_provider=self.mock_provider_factory(),
            on_route_event=on_route_event,
        )

        evaluator = PromptGoalEvaluator(client=router, model="role:evaluator")
        goal_events_sink = ObservableEventList(
            on_append=lambda ev: self.event_bus.publish(
                run_id, {"type": "goal_status", "goal": ev}
            )
        )

        if restored_goal_events is not None:
            goal = GoalController.restore(
                evaluator=evaluator,
                events=restored_goal_events,
                block_cap=self.settings.stop_hook_block_cap,
            )
            goal.events = ObservableEventList(
                goal.events,
                on_append=lambda ev: self.event_bus.publish(
                    run_id, {"type": "goal_status", "goal": ev}
                ),
            )
        else:
            goal = GoalController(
                evaluator=evaluator,
                block_cap=self.settings.stop_hook_block_cap,
                events=goal_events_sink,
            )
            if goal_condition and goal_condition.strip():
                goal.set_goal(goal_condition.strip())

        workflow = WorkflowExecutor(
            store=self.settings.runtime_dir,
            runner_factory=lambda: AnthropicAgentRunner(
                router, model="role:batch_worker"
            ),
            on_event=lambda ev: self.event_bus.publish(run_id, ev),
        )

        tasks = TaskGraphManager(
            workdir,
            on_change=lambda snapshot: self.event_bus.publish(
                run_id, {"type": "task_dag_updated", "tasks": snapshot}
            ),
        )

        managed_holder: dict[str, ManagedRun] = {}

        def approval_callback(
            tool_name: str, arguments: dict[str, Any], reason: str
        ) -> bool:
            managed_ref = managed_holder["run"]
            approval_id = f"apr_{secrets.token_hex(6)}"
            pending = PendingApproval(
                approval_id=approval_id,
                run_id=run_id,
                tool_name=tool_name,
                arguments=arguments,
                reason=reason,
            )
            with self._lock:
                managed_ref.pending_approvals[approval_id] = pending
                prev_status = managed_ref.status
                managed_ref.status = "waiting_approval"

            self.event_bus.publish(
                run_id,
                {
                    "type": "approval_required",
                    **pending.to_public_dict(),
                },
            )
            signaled = pending.event.wait(timeout=self.approval_timeout_seconds)
            with self._lock:
                managed_ref.status = prev_status
                managed_ref.pending_approvals.pop(approval_id, None)
            return bool(signaled and pending.approved)

        permissions = PermissionGuard(
            workdir,
            plan_mode=plan_mode,
            approval_callback=approval_callback,
        )

        def on_loop_event(ev: dict[str, Any]) -> None:
            self.event_bus.publish(run_id, ev)
            if "run" in managed_holder:
                self._persist(managed_holder["run"])

        loop = HarnessLoop(
            client=router,
            workdir=workdir,
            model="role:coordinator",
            goal_controller=goal,
            workflow_executor=workflow,
            permission_guard=permissions,
            tasks=tasks,
            max_turns=max_turns,
            on_event=on_loop_event,
        )
        if restored_messages is not None:
            loop.messages = list(restored_messages)
            loop.active_request = prompt

        managed = ManagedRun(
            run_id=run_id,
            workdir=workdir,
            prompt=prompt,
            loop=loop,
            router=router,
            goal=goal,
        )
        managed_holder["run"] = managed
        return managed

    def _launch_worker(
        self,
        managed: ManagedRun,
        *,
        prompt: str | None,
        is_resume: bool,
    ) -> None:
        def worker() -> None:
            managed.status = "running"
            self._persist(managed)
            self.event_bus.publish(
                managed.run_id,
                {
                    "type": "run_started",
                    "prompt": prompt or managed.prompt,
                    "resume": is_resume,
                },
            )
            try:
                if is_resume and not prompt:
                    # Continue directly from restored messages without duplicating user prompt
                    if managed.goal.active is not None:
                        managed.goal.begin_query()
                    result = asyncio.run(managed.loop._execute_loop())
                else:
                    result = asyncio.run(
                        managed.loop.run_turn(prompt or managed.prompt)
                    )
                managed.status = result.status
                managed.result_text = result.text
                managed.result_reason = result.reason
                self._persist(managed)
                self.event_bus.publish(
                    managed.run_id,
                    {
                        "type": "run_finished",
                        "status": result.status,
                        "text": result.text,
                        "reason": result.reason,
                        "ledger": managed.router.ledger.snapshot(),
                    },
                )
            except Exception as exc:
                managed.status = "error"
                managed.result_reason = f"{type(exc).__name__}: {exc}"
                self._persist(managed)
                self.event_bus.publish(
                    managed.run_id,
                    {
                        "type": "run_failed",
                        "error": managed.result_reason,
                    },
                )

        thread = threading.Thread(
            target=worker, name=f"aegis-{managed.run_id}", daemon=True
        )
        managed.thread = thread
        thread.start()

    def _persist(self, managed: ManagedRun) -> None:
        self.checkpointer.save_snapshot(
            run_id=managed.run_id,
            workdir=managed.workdir,
            prompt=managed.prompt,
            status=managed.status,
            plan_mode=managed.loop.permissions.plan_mode,
            goal_condition=(
                managed.goal.active.condition if managed.goal.active else None
            ),
            messages=managed.loop.messages,
            goal_events=list(managed.goal.events),
            ledger=managed.router.ledger.snapshot(),
            result_text=managed.result_text,
            result_reason=managed.result_reason,
        )