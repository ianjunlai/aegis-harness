from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.router import HybridRouterClient, MockProvider
from config.settings import Settings, load_routing_config
from core.workflow import (
    DEMO_CHANGES,
    AnthropicAgentRunner,
    RunLockManager,
    SimpleJsonSchema,
    WorkflowExecutor,
    WorkflowInputError,
)


def test_run_lock_rejects_concurrent_duplicate_run_id(tmp_path: Path) -> None:
    """Verify RunLockManager raises WorkflowInputError when a run_id is already locked."""
    locks = RunLockManager(store=tmp_path)
    run_id = locks.reserve_run_id({"name": "demo", "description": "test"})

    with locks.acquire(run_id):
        with pytest.raises(WorkflowInputError, match="already active"):
            with locks.acquire(run_id):
                pass


@pytest.mark.asyncio
async def test_workflow_run_and_resume_replays_journal_cache(tmp_path: Path) -> None:
    """Verify fresh run writes journal and resume replays all steps with zero new calls."""
    events: list[dict] = []
    executor = WorkflowExecutor(store=tmp_path, on_event=events.append)

    first = await executor.run(
        name="review-changes",
        args={"budget": None, "changes": DEMO_CHANGES},
    )
    assert first["task"]["status"] == "completed"
    assert first["task"]["usage"]["agents"] > 0
    run_id = first["task"]["runId"]
    assert (tmp_path / f"{run_id}.journal.jsonl").exists()

    resumed = await executor.run(
        name="review-changes",
        args={"budget": None, "changes": DEMO_CHANGES},
        resume_from_run_id=run_id,
    )
    assert resumed["task"]["status"] == "completed"
    assert resumed["task"]["usage"]["agents"] == 0
    assert resumed["task"]["usage"]["tokens"] == 0
    assert resumed["result"] == first["result"]
    assert any(
        p.get("type") == "workflow_agent" and p.get("status") == "cached"
        for p in resumed["task"]["progress"]
    )
    assert len(events) > 0


@pytest.mark.asyncio
async def test_workflow_budget_guard_marks_task_failed(tmp_path: Path) -> None:
    """Verify exceeding token budget fails the workflow cleanly instead of overspending."""
    executor = WorkflowExecutor(store=tmp_path)

    out = await executor.run(
        name="review-changes",
        args={"budget": 1, "changes": DEMO_CHANGES},
    )
    assert out["task"]["status"] == "failed"
    assert "token budget exceeded" in out["result"]["error"]


@pytest.mark.asyncio
async def test_workflow_schema_retry_escalates_via_hybrid_router(tmp_path: Path) -> None:
    """Verify invalid JSON on first attempt triggers retry and escalates to cloud_primary."""
    settings = Settings(app_mode="mock")
    mock = MockProvider()
    router = HybridRouterClient(
        settings=settings,
        routing_config=load_routing_config(),
        mock_provider=mock,
    )

    # First attempt returns invalid JSON; second attempt returns valid JSON matching schema
    mock.enqueue_response("batch_worker", "not valid json")
    mock.enqueue_response(
        "batch_worker",
        json.dumps({"ok": True, "summary": "recovered on escalation"}),
    )

    executor = WorkflowExecutor(
        store=tmp_path,
        runner_factory=lambda: AnthropicAgentRunner(router, model="role:batch_worker"),
    )

    schema = {
        "type": "object",
        "required": ["ok", "summary"],
        "properties": {"ok": {"type": "boolean"}, "summary": {"type": "string"}},
    }

    async def single_step(ctx, _args):
        return await ctx.agent("Produce summary", schema=schema, label="step-1")

    meta = {"name": "escalation-test", "description": "Test schema retry escalation"}
    executor.register(meta, single_step)

    out = await executor.run("escalation-test")
    assert out["task"]["status"] == "completed"
    assert out["result"]["ok"] is True
    assert router.ledger.fallback_count == 1
    assert router.ledger.by_provider["cloud_primary"].calls == 1


def test_simple_json_schema_validation() -> None:
    """Verify SimpleJsonSchema catches missing keys and enum mismatches."""
    validator = SimpleJsonSchema(
        {
            "type": "object",
            "required": ["severity"],
            "properties": {"severity": {"type": "string", "enum": ["high", "low"]}},
        }
    )
    assert validator.validate({"severity": "high"}) == (True, None)
    ok, err = validator.validate({"severity": "critical"})
    assert ok is False
    assert err is not None and "expected one of" in err