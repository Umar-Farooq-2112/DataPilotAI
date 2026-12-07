"""Unit tests for tools/kb_eval/budget_guard.py (SPEC-020 R6/AC2/AC3): stop-before-call logic,
no Postgres or LLM gateway involved - estimated cost is passed in already computed."""

from tools.kb_eval.budget_guard import check_budget


def test_fake_provider_always_proceeds_regardless_of_budget_or_confirm() -> None:
    decision = check_budget(
        estimated_cost_usd=1_000.0, eval_budget_usd=0.01, confirm=False, provider_is_fake=True
    )
    assert decision.proceed is True


def test_real_provider_without_confirm_stops() -> None:
    decision = check_budget(
        estimated_cost_usd=0.001, eval_budget_usd=None, confirm=False, provider_is_fake=False
    )
    assert decision.proceed is False
    assert "confirm" in decision.reason.lower()


def test_real_provider_confirmed_no_budget_set_proceeds() -> None:
    decision = check_budget(
        estimated_cost_usd=1_000.0, eval_budget_usd=None, confirm=True, provider_is_fake=False
    )
    assert decision.proceed is True


def test_real_provider_confirmed_over_budget_still_stops() -> None:
    decision = check_budget(
        estimated_cost_usd=5.0, eval_budget_usd=0.01, confirm=True, provider_is_fake=False
    )
    assert decision.proceed is False
    assert "budget" in decision.reason.lower()


def test_real_provider_confirmed_within_budget_proceeds() -> None:
    decision = check_budget(
        estimated_cost_usd=0.005, eval_budget_usd=0.01, confirm=True, provider_is_fake=False
    )
    assert decision.proceed is True
