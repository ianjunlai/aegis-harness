from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.router import HybridRouterClient, MockProvider, TextBlock, ToolUseBlock
from config.settings import Settings, load_routing_config
from core.goal import GoalController, PromptGoalEvaluator
from core.harness import (
    BackgroundRunner,
    ContextCompactor,
    HarnessLoop,
    SandboxExecutor,
    SubagentRunner,
    TaskGraphManager,
)
from core.workflow import DEMO_CHANGES, WorkflowExecutor


def _make_router() -> tuple[HybridRouterClient, MockProvider]:
    settings = Settings(app_mode="mock")
    mock = MockProvider()
    router = HybridRouterClient(
        settings=settings,
        routing_config=load_routing_config(),
        mock_provider=mock,
    )
    return router, mock


def test_task_graph_dependencies_cycle_detection_and_unblock(tmp_path: Path) -> None:
    """Verify TaskGraphManager enforces DAG dependencies, blocks cycles, and unblocks on completion."""
    snapshots: list[list[dict]] = []
    mgr = TaskGraphManager(tmp_path, on_change=snapshots.append)

    t1 = mgr.create_task("Write patch", "Fix parser bug")
    t2 = mgr.create_task("Run tests", "Verify parser suite")
    mgr.update_task(t2.id, [t1.id])

    with pytest.raises(ValueError, match="Dependency cycle"):
        mgr.update_task(t1.id, [t2.id])

    assert "Blocked by" in mgr.claim_task(t2.id)
    assert mgr.claim_task(t1.id).startswith("Claimed")
    done_msg = mgr.complete_task(t1.id)
    assert "Unblocked: Run tests" in done_msg
    assert mgr.claim_task(t2.id).startswith("Claimed")
    assert len(snapshots) >= 4


def test_context_compactor_micro_and_summary(tmp_path: Path) -> None:
    """Verify micro_compact offloads old tool outputs and compact_history summarizes via router."""
    router, _ = _make_router()
    compactor = ContextCompactor(
        router, tmp_path, keep_recent_tool_results=1, context_limit=1000
    )

    messages = [
        {"role": "user", "content": "Inspect logs"},
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "old_1",
                    "content": "X" * 400,
                }
            ],
        },
        {"role": "assistant", "content": [{"type": "text", "text": "Noted."}]},
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "recent_2",
                    "content": "Y" * 400,
                }
            ],
        },
        {"role": "assistant", "content": [{"type": "text", "text": "Done."}]},
    ]

    compactor.micro_compact(messages)
    old_content = messages[1]["content"][0]["content"]
    recent_content = messages[3]["content"][0]["content"]
    assert old_content.startswith("[Earlier tool result saved at ")
    assert recent_content == "Y" * 400

    compacted = compactor.compact_history(messages, "Inspect logs")
    assert len(compacted) == 1
    assert "Authoritative request:\nInspect logs" in compacted[0]["content"]


def test_background_runner_executes_and_collects_notification(tmp_path: Path) -> None:
    """Verify BackgroundRunner executes a shell command asynchronously and emits XML notification."""
    executor = SandboxExecutor(tmp_path)
    runner = BackgroundRunner(executor)
    block = ToolUseBlock(
        id="bg_call_1",
        name="bash",
        input={"command": "echo bg_ok", "run_in_background": True},
    )

    bg_id = runner.start(block)
    assert bg_id == "bg_0001"
    runner.wait_all(timeout=5.0)
    assert not runner.has_running()
    assert runner.has_pending_notifications()

    notes = runner.collect_notifications()
    assert len(notes) == 1
    assert "<status>completed</status>" in notes[0]
    assert "bg_ok" in notes[0]


def test_subagent_runner_explores_read_only(tmp_path: Path) -> None:
    """Verify SubagentRunner executes read_file in isolation and returns its final summary."""
    (tmp_path / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
    router, mock = _make_router()

    mock.enqueue_response(
        "subagent",
        [ToolUseBlock(id="sub_1", name="read_file", input={"path": "app.py"})],
    )
    mock.enqueue_response("subagent", "Found VALUE = 42 in app.py.")

    sub = SubagentRunner(router, SandboxExecutor(tmp_path))
    summary = sub.run("Find VALUE in app.py")
    assert "VALUE = 42" in summary
    assert router.ledger.by_role["subagent"] == 2


@pytest.mark.asyncio
async def test_harness_loop_end_to_end_with_workflow_and_goal_gate(tmp_path: Path) -> None:
    """Verify full s15 + s16 + s17 loop: Workflow tool -> Goal block -> bash verification -> achieved."""
    router, mock = _make_router()
    workflow = WorkflowExecutor(store=tmp_path / ".runtime")
    evaluator = PromptGoalEvaluator(client=router, model="role:evaluator")
    goal = GoalController(evaluator=evaluator, block_cap=3)
    goal.set_goal("Run verification command and confirm exit_code=0")

    # Turn 1: coordinator invokes s16 Workflow tool
    mock.enqueue_response(
        "coordinator",
        [
            ToolUseBlock(
                id="call_wf",
                name="Workflow",
                input={"name": "review-changes", "args": {"changes": DEMO_CHANGES}},
            )
        ],
    )
    # Turn 2: coordinator tries to stop early without running bash verification
    mock.enqueue_response("coordinator", "Workflow done, looks good.")
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": False, "impossible": False, "reason": "No exit_code=0 proof yet."}),
    )
    # Turn 3: after block, coordinator runs bash verification
    mock.enqueue_response(
        "coordinator",
        [ToolUseBlock(id="call_bash", name="bash", input={"command": "echo verified"})],
    )
    # Turn 4: coordinator reports verified output -> evaluator approves
    mock.enqueue_response("coordinator", "Verification passed with exit_code=0.")
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": True, "impossible": False, "reason": "exit_code=0 observed."}),
    )

    events: list[dict] = []
    loop = HarnessLoop(
        client=router,
        workdir=tmp_path,
        goal_controller=goal,
        workflow_executor=workflow,
        on_event=events.append,
    )

    result = await loop.run_turn("Audit changes and verify build")
    assert result.status == "achieved"
    assert "exit_code=0" in result.reason
    assert goal.active is None

    eval_events = [e for e in events if e["type"] == "goal_evaluation"]
    assert [e["action"] for e in eval_events] == ["block", "achieved"]