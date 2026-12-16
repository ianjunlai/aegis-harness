from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.router import MockProvider, TextBlock, ToolUseBlock
from backend.runtime import (
    EventBus,
    ObservableEventList,
    RunOrchestrator,
    SessionCheckpointer,
)
from config.settings import Settings


def _test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_mode="mock",
        runtime_dir=tmp_path / ".runtime",
        db_path=tmp_path / ".runtime" / "test.db",
    )


@pytest.mark.asyncio
async def test_event_bus_replays_and_streams_observable_list() -> None:
    """Verify ObservableEventList forwards appends to EventBus and async subscribers receive them."""
    bus = EventBus()
    obs = ObservableEventList(
        on_append=lambda ev: bus.publish("run_demo", {"type": "goal_status", "goal": ev})
    )
    obs.append({"active": True, "reason": "goal set"})
    bus.publish("run_demo", {"type": "run_finished", "status": "achieved"})

    received: list[dict] = []
    async for ev in bus.subscribe("run_demo", replay=True):
        received.append(ev)

    assert [e["type"] for e in received] == ["goal_status", "run_finished"]
    assert received[0]["goal"]["reason"] == "goal set"


def test_checkpointer_roundtrip_serializes_router_blocks(tmp_path: Path) -> None:
    """Verify SessionCheckpointer serializes TextBlock/ToolUseBlock and reloads clean JSON."""
    cp = SessionCheckpointer(db_path=tmp_path / "aegis.db")
    cp.save_snapshot(
        run_id="run_abc",
        workdir=tmp_path,
        prompt="Fix bug",
        status="running",
        plan_mode=True,
        goal_condition="pytest=0",
        messages=[
            {"role": "user", "content": "Fix bug"},
            {
                "role": "assistant",
                "content": [
                    TextBlock(text="Inspecting"),
                    ToolUseBlock(id="t1", name="read_file", input={"path": "a.py"}),
                ],
            },
        ],
        goal_events=[{"type": "goal_status", "active": True, "condition": "pytest=0"}],
        ledger={"total_calls": 1},
    )

    loaded = cp.load_snapshot("run_abc")
    assert loaded is not None
    assert loaded["plan_mode"] is True
    assert loaded["messages"][1]["content"][0] == {"type": "text", "text": "Inspecting"}
    assert loaded["messages"][1]["content"][1]["name"] == "read_file"


def test_orchestrator_end_to_end_run_and_sqlite_state(tmp_path: Path) -> None:
    """Verify RunOrchestrator runs s15+s17 loop, publishes SSE events, and persists SQLite state."""
    mock = MockProvider()
    mock.enqueue_response("coordinator", "Done editing.")
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": False, "impossible": False, "reason": "Need exit_code=0."}),
    )
    mock.enqueue_response(
        "coordinator",
        [ToolUseBlock(id="c1", name="bash", input={"command": "echo ok"})],
    )
    mock.enqueue_response("coordinator", "Verified exit_code=0.")
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": True, "impossible": False, "reason": "exit_code=0 verified."}),
    )

    orchestrator = RunOrchestrator(
        settings=_test_settings(tmp_path),
        mock_provider_factory=lambda: mock,
    )

    run_id = orchestrator.create_run(
        prompt="Verify build",
        workdir=tmp_path,
        goal_condition="Command exits with code 0",
    )
    orchestrator.wait_for_run(run_id, timeout=10.0)

    state = orchestrator.get_state(run_id)
    assert state is not None
    assert state["status"] == "achieved"
    assert state["ledger"]["total_calls"] == 5

    event_types = [e["type"] for e in orchestrator.event_bus.history(run_id)]
    assert "run_started" in event_types
    assert "goal_evaluation" in event_types
    assert "metrics_updated" in event_types
    assert "run_finished" in event_types


@pytest.mark.asyncio
async def test_orchestrator_human_approval_gate_unblocks_worker(tmp_path: Path) -> None:
    """Verify high-risk bash command pauses for approval_required and resumes on approve()."""
    target = tmp_path / "temp.txt"
    target.write_text("delete me", encoding="utf-8")

    mock = MockProvider()
    mock.enqueue_response(
        "coordinator",
        [ToolUseBlock(id="rm_1", name="bash", input={"command": "rm temp.txt"})],
    )
    mock.enqueue_response("coordinator", "Cleanup attempted.")

    orchestrator = RunOrchestrator(
        settings=_test_settings(tmp_path),
        mock_provider_factory=lambda: mock,
    )

    run_id = orchestrator.create_run(
        prompt="Remove temporary file",
        workdir=tmp_path,
    )

    approval_id: str | None = None
    async for ev in orchestrator.event_bus.subscribe(run_id, replay=True):
        if ev["type"] == "approval_required":
            approval_id = ev["approval_id"]
            orchestrator.approve(run_id, approval_id, approved=False, comment="Keep file")
        if ev["type"] == "run_finished":
            break

    orchestrator.wait_for_run(run_id, timeout=5.0)
    assert approval_id is not None
    # Because approval was denied, temp.txt must remain untouched
    assert target.exists()


def test_orchestrator_resume_restores_goal_and_messages(tmp_path: Path) -> None:
    """Verify resume_run reloads messages and active GoalController from SQLite checkpoint."""
    settings = _test_settings(tmp_path)
    cp = SessionCheckpointer(db_path=settings.db_path)

    # Seed a simulated interrupted run checkpoint with an active goal
    cp.save_snapshot(
        run_id="run_interrupted",
        workdir=tmp_path,
        prompt="Complete migration",
        status="interrupted",
        plan_mode=False,
        goal_condition="Migration script exits with code 0",
        messages=[
            {"role": "user", "content": "Complete migration"},
            {"role": "assistant", "content": [{"type": "text", "text": "Step 1 done."}]},
        ],
        goal_events=[
            {
                "type": "goal_status",
                "condition": "Migration script exits with code 0",
                "active": True,
                "met": False,
                "failed": False,
                "reason": "goal set",
                "iterations": 0,
                "duration": 0,
            }
        ],
        ledger={"total_calls": 1},
    )

    mock = MockProvider()
    mock.enqueue_response("coordinator", "Migration finished. exit_code=0")
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": True, "impossible": False, "reason": "exit_code=0 confirmed."}),
    )

    orchestrator = RunOrchestrator(
        checkpointer=cp,
        settings=settings,
        mock_provider_factory=lambda: mock,
    )

    orchestrator.resume_run("run_interrupted")
    orchestrator.wait_for_run("run_interrupted", timeout=10.0)

    state = orchestrator.get_state("run_interrupted")
    assert state is not None
    assert state["status"] == "achieved"
    assert state["message_count"] >= 3