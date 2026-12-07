"""The budget guard (SPEC-020 R6, AC2/AC3, ADR-013): stops an eval invocation before any
`core/llm_gateway` call, not after. `check_budget` is the pure decision; the estimated cost
itself is computed by the caller (`run.py`) from `core.llm_gateway.budget.estimate_tokens` plus
`core.llm_gateway.budget.estimate_cost_usd` against the real `ModelPrice` ledger, so this module
stays dependency-free and independently testable.
"""

from __future__ import annotations

from pydantic import BaseModel


class BudgetDecision(BaseModel):
    proceed: bool
    reason: str


def check_budget(
    *,
    estimated_cost_usd: float,
    eval_budget_usd: float | None,
    confirm: bool,
    provider_is_fake: bool,
) -> BudgetDecision:
    """The `fake` provider costs nothing and needs no confirmation - it exists precisely so the
    pipeline can be validated before any real spend. A real provider always requires `--confirm`
    first (AC2), and - when `eval_budget_usd` is set - is still blocked if the estimate exceeds
    it even with `--confirm` (AC3): the budget is enforced, not advisory."""
    if provider_is_fake:
        return BudgetDecision(proceed=True, reason="fake provider: no cost, no gateway call")

    if not confirm:
        return BudgetDecision(
            proceed=False,
            reason=(
                f"real provider: estimated cost ${estimated_cost_usd:.4f} - "
                "pass --confirm to proceed"
            ),
        )

    if eval_budget_usd is not None and estimated_cost_usd > eval_budget_usd:
        return BudgetDecision(
            proceed=False,
            reason=(
                f"estimated cost ${estimated_cost_usd:.4f} exceeds EVAL_BUDGET_USD "
                f"${eval_budget_usd:.4f}"
            ),
        )

    return BudgetDecision(proceed=True, reason=f"estimated cost ${estimated_cost_usd:.4f}")


__all__ = ["BudgetDecision", "check_budget"]
