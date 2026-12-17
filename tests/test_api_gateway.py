from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.router import MockProvider, ToolUseBlock
from backend.runtime import RunOrchestrator, SessionCheckpointer
from config.settings import Settings


def _build_test_client(
    tmp_path: Path,
    mock: MockProvider | None = None,
    checkpointer: SessionCheckpointer | None = None,
) -> tuple[TestClient, RunOrchestrator]:
    settings = Settings(
        app_mode="mock",
        runtime_dir=tmp_path / ".runtime",
        db_path=tmp_path / ".runtime" / "api_test.db",
    )
    provider = mock or MockProvider()
    orchestrator = RunOrchestrator(
        settings=settings,
        checkpointer=checkpointer,
        mock_provider_factory=lambda: provider,
    )
    app = create_app(orchestrator=orchestrator)
    return TestClient(app), orchestrator


def _parse_sse_events(body: str) -> list[dict]:
    """Parse standard SSE blocks into a list of decoded JSON data payloads."""
    events: list[dict] = []
    for chunk in body.strip().split("\n\n"):
        for line in chunk.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line.removeprefix("data: ")))
    return events


def test_health_and_run_lifecycle_endpoints(tmp_path: Path) -> None:
    """Verify /api/health, POST /api/runs, GET /state, GET /runs, and SSE /stream."""
    mock = MockProvider()
    mock.enqueue_response(
        "coordinator",
        [ToolUseBlock(id="b1", name="bash", input={"command": "echo api_ok"})],
    )
    mock.enqueue_response("coordinator", "Finished check. exit_code=0")
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": True, "impossible": False, "reason": "exit_code=0 observed."}),
    )

    client, orchestrator = _build_test_client(tmp_path, mock=mock)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "app_mode": "mock"}

    created = client.post(
        "/api/runs",
        json={
            "prompt": "Run verification",
            "workdir": str(tmp_path),
            "goal_condition": "Command exits with code 0",
        },
    )
    assert created.status_code == 201
    run_id = created.json()["run_id"]

    orchestrator.wait_for_run(run_id, timeout=10.0)

    state_res = client.get(f"/api/runs/{run_id}/state")
    assert state_res.status_code == 200
    assert state_res.json()["status"] == "achieved"

    runs_res = client.get("/api/runs")
    assert runs_res.status_code == 200
    assert any(r["run_id"] == run_id for r in runs_res.json()["runs"])

    stream_res = client.get(f"/api/runs/{run_id}/stream")
    assert stream_res.status_code == 200
    assert "text/event-stream" in stream_res.headers["content-type"]
    sse_events = _parse_sse_events(stream_res.text)
    event_types = [e["type"] for e in sse_events]
    assert "run_started" in event_types
    assert "goal_evaluation" in event_types
    assert "run_finished" in event_types


def test_goal_patch_and_plan_approval_endpoints(tmp_path: Path) -> None:
    """Verify PATCH /goal updates or clears active goal and POST /approve unlocks Plan Mode."""
    client, orchestrator = _build_test_client(tmp_path)

    created = client.post(
        "/api/runs",
        json={
            "prompt": "Inspect repository",
            "workdir": str(tmp_path),
            "plan_mode": True,
        },
    )
    run_id = created.json()["run_id"]
    orchestrator.wait_for_run(run_id, timeout=10.0)

    # Update goal via PATCH
    patch_set = client.patch(
        f"/api/runs/{run_id}/goal",
        json={"condition": "pytest exits with code 0"},
    )
    assert patch_set.status_code == 200
    assert patch_set.json()["goal_condition"] == "pytest exits with code 0"

    # Clear goal via PATCH
    patch_clear = client.patch(
        f"/api/runs/{run_id}/goal",
        json={"condition": None},
    )
    assert patch_clear.status_code == 200
    assert patch_clear.json()["goal_condition"] is None

    # Approve Plan Mode gate via POST /approve
    approve_res = client.post(
        f"/api/runs/{run_id}/approve",
        json={"approval_id": "plan", "approved": True, "comment": "Looks good"},
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["approved"] is True
    assert client.get(f"/api/runs/{run_id}/state").json()["plan_approved"] is True


def test_resume_endpoint_recovers_interrupted_checkpoint(tmp_path: Path) -> None:
    """Verify POST /api/runs/{run_id}/resume continues an interrupted SQLite run."""
    db_path = tmp_path / ".runtime" / "api_test.db"
    cp = SessionCheckpointer(db_path=db_path)
    cp.save_snapshot(
        run_id="run_resume_http",
        workdir=tmp_path,
        prompt="Fix failing test",
        status="interrupted",
        plan_mode=False,
        goal_condition="Tests pass with exit_code=0",
        messages=[{"role": "user", "content": "Fix failing test"}],
        goal_events=[
            {
                "type": "goal_status",
                "condition": "Tests pass with exit_code=0",
                "active": True,
                "met": False,
                "failed": False,
                "reason": "goal set",
                "iterations": 0,
                "duration": 0,
            }
        ],
        ledger={"total_calls": 0},
    )

    mock = MockProvider()
    mock.enqueue_response("coordinator", "Patched and verified. exit_code=0")
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": True, "impossible": False, "reason": "exit_code=0 verified."}),
    )

    client, orchestrator = _build_test_client(tmp_path, mock=mock, checkpointer=cp)

    res = client.post("/api/runs/run_resume_http/resume", json={})
    assert res.status_code == 200
    orchestrator.wait_for_run("run_resume_http", timeout=10.0)

    state = client.get("/api/runs/run_resume_http/state").json()
    assert state["status"] == "achieved"


def test_missing_run_returns_404(tmp_path: Path) -> None:
    """Verify unknown run_id returns 404 across state, stream, goal, and resume endpoints."""
    client, _ = _build_test_client(tmp_path)

    assert client.get("/api/runs/run_missing/state").status_code == 404
    assert client.get("/api/runs/run_missing/stream").status_code == 404
    assert client.patch("/api/runs/run_missing/goal", json={"condition": "x"}).status_code == 404
    assert client.post("/api/runs/run_missing/resume", json={}).status_code == 404