"""Budget estimation and enforcement (R4), acceptance criterion 13."""

import pytest

from core.llm_gateway.errors import BudgetExceeded
from core.llm_gateway.testing import use_fake_gateway
from tests.unit.llm_gateway.conftest import make_request


async def test_no_budget_configured_never_blocks() -> None:
    h = use_fake_gateway(run_budget_usd=None, budget_enforce=True)
    resp = await h.gateway.generate("small", make_request())
    assert resp.text is not None


async def test_no_run_id_skips_the_budget_check() -> None:
    h = use_fake_gateway(run_budget_usd=0.0000001, budget_enforce=True)
    req = make_request()  # context.run_id is None by default
    resp = await h.gateway.generate("small", req)
    assert resp.text is not None


async def test_over_budget_raises_when_enforced() -> None:
    h = use_fake_gateway(run_budget_usd=0.0000001, budget_enforce=True)
    h.cost_ledger.prices[("fake", "fake-model")] = (1_000_000.0, 1_000_000.0, 1_000_000.0)
    req = make_request()
    req = req.model_copy(update={"context": req.context.model_copy(update={"run_id": "run_1"})})
    with pytest.raises(BudgetExceeded):
        await h.gateway.generate("small", req)
    assert len(h.fake.call_log) == 0


async def test_over_budget_only_warns_when_not_enforced() -> None:
    h = use_fake_gateway(run_budget_usd=0.0000001, budget_enforce=False)
    h.cost_ledger.prices[("fake", "fake-model")] = (1_000_000.0, 1_000_000.0, 1_000_000.0)
    req = make_request()
    req = req.model_copy(update={"context": req.context.model_copy(update={"run_id": "run_1"})})
    resp = await h.gateway.generate("small", req)
    assert resp.text is not None
    assert len(h.fake.call_log) == 1


async def test_spend_so_far_accumulates_across_calls() -> None:
    h = use_fake_gateway(run_budget_usd=1.0, budget_enforce=True)
    h.cost_ledger.prices[("fake", "fake-model")] = (0.01, 0.01, 0.01)
    req = make_request()
    req = req.model_copy(update={"context": req.context.model_copy(update={"run_id": "run_1"})})
    # cheap calls should succeed repeatedly without tripping the budget
    for _ in range(3):
        await h.gateway.generate("small", req)
    assert len(h.fake.call_log) == 3
