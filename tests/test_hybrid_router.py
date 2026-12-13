from __future__ import annotations

import json

from backend.router import HybridRouterClient, MockProvider
from config.settings import Settings, load_routing_config


def _make_mock_router() -> tuple[HybridRouterClient, MockProvider]:
    settings = Settings(app_mode="mock")
    mock = MockProvider()
    router = HybridRouterClient(
        settings=settings,
        routing_config=load_routing_config(),
        mock_provider=mock,
    )
    return router, mock


def test_role_based_routing_defaults() -> None:
    """Coordinator uses cloud_primary while evaluator and batch_worker use cloud_fast."""
    router, _ = _make_mock_router()

    coord_res = router.messages.create(
        model="role:coordinator",
        messages=[{"role": "user", "content": "Plan the refactor"}],
    )
    eval_res = router.messages.create(
        model="role:evaluator",
        messages=[{"role": "user", "content": "Check transcript"}],
    )
    batch_res = router.messages.create(
        model="role:batch_worker",
        messages=[{"role": "user", "content": "Inspect file A"}],
    )

    assert coord_res.provider == "cloud_primary"
    assert eval_res.provider == "cloud_fast"
    assert batch_res.provider == "cloud_fast"
    assert not batch_res.escalated


def test_schema_retry_escalates_to_primary() -> None:
    """Batch worker escalates from cloud_fast to cloud_primary after retry threshold."""
    router, _ = _make_mock_router()

    escalated_res = router.messages.create(
        model="role:batch_worker",
        messages=[{"role": "user", "content": "Return strict JSON"}],
        retry_attempt=2,
    )

    assert escalated_res.provider == "cloud_primary"
    assert escalated_res.escalated is True
    assert router.ledger.fallback_count == 1


def test_disabled_local_provider_falls_back_cleanly() -> None:
    """Requesting disabled local_coder automatically falls back to cloud_fast."""
    router, _ = _make_mock_router()

    res = router.messages.create(
        model="local_coder",
        messages=[{"role": "user", "content": "Summarize function"}],
    )

    assert res.provider == "cloud_fast"
    assert res.escalated is True


def test_scripted_evaluator_gate_simulation() -> None:
    """MockProvider replays scripted block-then-approve evaluator decisions."""
    router, mock = _make_mock_router()
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": False, "impossible": False, "reason": "Tests not run yet."}),
    )
    mock.enqueue_response(
        "evaluator",
        json.dumps({"ok": True, "impossible": False, "reason": "exit_code=0 verified."}),
    )

    first = router.messages.create(
        model="role:evaluator",
        messages=[{"role": "user", "content": "Turn 1"}],
    )
    second = router.messages.create(
        model="role:evaluator",
        messages=[{"role": "user", "content": "Turn 2"}],
    )

    assert json.loads(first.content[0].text)["ok"] is False
    assert json.loads(second.content[0].text)["ok"] is True
    assert router.ledger.total_calls == 2