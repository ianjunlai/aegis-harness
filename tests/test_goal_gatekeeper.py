from __future__ import annotations

import json
import pytest

from backend.router import HybridRouterClient, MockProvider
from config.settings import Settings, load_routing_config
from core.goal import GoalController, PromptGoalEvaluator, TranscriptFormatter


def _make_controller(block_cap: int = 2) -> tuple[GoalController, MockProvider]:
    """Build a GoalController wired to HybridRouterClient in offline mock mode."""
    settings = Settings(app_mode="mock")
    mock = MockProvider()
    router = HybridRouterClient(
        settings=settings,
        routing_config=load_routing_config(),
        mock_provider=mock,
    )
    evaluator = PromptGoalEvaluator(client=router, model="role:evaluator")
    controller = GoalController(evaluator=evaluator, block_cap=block_cap)
    return controller, mock


def test_transcript_trims_oversized_newest_message() -> None:
    """Verify oversized single message preserves head/tail with middle omitted marker."""
    formatter = TranscriptFormatter(max_characters=120)
    messages = [{"role": "assistant", "content": "A" * 100 + "B" * 100}]
    rendered = formatter.format(messages)

    assert "...[middle omitted]..." in rendered
    assert len(rendered) <= 120


@pytest.mark.asyncio
async def test_goal_blocks_then_achieves_and_records_events() -> None:
    """Verify block-then-achieved transition and goal_status event logging."""
    controller, mock = _make_controller(block_cap=3)
    controller.set_goal("pytest exits with code 0")

    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": False, "impossible": False, "reason": "No test run yet."}),
    )
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": True, "impossible": False, "reason": "pytest exit_code=0."}),
    )

    first = await controller.evaluate_after_turn(
        [{"role": "assistant", "content": "I edited the file."}]
    )
    assert first.action == "block"
    assert controller.active is not None
    assert controller.active.iterations == 1

    second = await controller.evaluate_after_turn(
        [{"role": "assistant", "content": "Ran pytest: exit_code=0"}]
    )
    assert second.action == "achieved"
    assert controller.active is None
    assert controller.events[-1]["met"] is True


@pytest.mark.asyncio
async def test_goal_defers_while_background_work_is_running() -> None:
    """Verify background_running=True returns defer without calling evaluator."""
    controller, _ = _make_controller()
    controller.set_goal("build finishes")

    decision = await controller.evaluate_after_turn([], background_running=True)
    assert decision.action == "defer"
    assert controller.active is not None
    assert controller.active.iterations == 0


@pytest.mark.asyncio
async def test_goal_error_on_contradictory_evaluator_verdict() -> None:
    """Verify ok=True and impossible=True raises GoalError handled as error decision."""
    controller, mock = _make_controller()
    controller.set_goal("deploy service")

    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": True, "impossible": True, "reason": "contradictory"}),
    )

    decision = await controller.evaluate_after_turn(
        [{"role": "assistant", "content": "Done"}]
    )
    assert decision.action == "error"
    assert "cannot return both ok and impossible" in decision.reason
    assert controller.active is not None


@pytest.mark.asyncio
async def test_goal_limit_circuit_breaker_and_restore() -> None:
    """Verify consecutive blocks beyond block_cap return limit and restore rebuilds state."""
    controller, mock = _make_controller(block_cap=1)
    controller.set_goal("all checks pass")

    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": False, "impossible": False, "reason": "check 1 failed"}),
    )
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": False, "impossible": False, "reason": "check 2 failed"}),
    )

    first = await controller.evaluate_after_turn([{"role": "assistant", "content": "try 1"}])
    second = await controller.evaluate_after_turn([{"role": "assistant", "content": "try 2"}])

    assert first.action == "block"
    assert second.action == "limit"
    assert controller.active is not None

    restored = GoalController.restore(
        evaluator=controller.evaluator,
        events=controller.events,
        block_cap=1,
    )
    assert restored.active is not None
    assert restored.active.condition == "all checks pass"