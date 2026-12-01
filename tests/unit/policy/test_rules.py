"""The policy engine (SPEC-009 R2, acceptance #3/#14): strictest-wins aggregation, fail-closed
on a rule that raises or times out, and each rule in isolation."""

from __future__ import annotations

import asyncio

import pytest

from core.policy.models import Decision, PolicyContext, ProposedAction
from core.policy.rules import (
    ConfirmedRules,
    McpWritePolicy,
    NodeApprovalPolicy,
    NoDeleteNoDdl,
    ReadOnlyByDefault,
    RowLimit,
    SqlAllowList,
    evaluate_all,
)

BASE_CTX = PolicyContext(
    connection_id="conn_1",
    has_write_login=True,
    workflow_has_db_write=True,
    node_approval_mode="auto",
    settings={"write_row_limit_approve": 1_000, "write_row_limit_block": 10_000},
)


def _write_action(**details: object) -> ProposedAction:
    base = {"statement_kind": "update", "affected_count": 1, "rule_results": []}
    base.update(details)
    return ProposedAction(kind="db_write", details=base)


# ---- individual rules -----------------------------------------------------------------------


async def test_read_only_by_default_blocks_without_write_login() -> None:
    ctx = BASE_CTX.model_copy(update={"has_write_login": False})
    decision = await ReadOnlyByDefault().evaluate(_write_action(), ctx)
    assert decision.result == "block"
    assert decision.reasons[0].code == "read_only_connection"


async def test_sql_allow_list_blocks_unexpected_statement_kind() -> None:
    decision = await SqlAllowList().evaluate(_write_action(statement_kind="select"), BASE_CTX)
    assert decision.result == "block"


async def test_no_delete_no_ddl_blocks_delete() -> None:
    decision = await NoDeleteNoDdl().evaluate(_write_action(statement_kind="delete"), BASE_CTX)
    assert decision.result == "block"


@pytest.mark.parametrize(
    ("affected", "expected"), [(10, "allow"), (1_200, "approve"), (12_000, "block")]
)
async def test_row_limit_tiers(affected: int, expected: str) -> None:
    decision = await RowLimit().evaluate(_write_action(affected_count=affected), BASE_CTX)
    assert decision.result == expected


async def test_confirmed_rules_hard_violation_blocks() -> None:
    action = _write_action(
        rule_results=[{"rule_id": "r1", "ok": False, "soft": False, "message": "bad"}]
    )
    decision = await ConfirmedRules().evaluate(action, BASE_CTX)
    assert decision.result == "block"
    assert "r1" in decision.reasons[0].details["rule_id"]


async def test_confirmed_rules_soft_violation_approves() -> None:
    action = _write_action(
        rule_results=[{"rule_id": "r2", "ok": False, "soft": True, "message": "soft bad"}]
    )
    decision = await ConfirmedRules().evaluate(action, BASE_CTX)
    assert decision.result == "approve"


async def test_node_approval_always_requires_approval_even_with_zero_rows() -> None:
    ctx = BASE_CTX.model_copy(update={"node_approval_mode": "always"})
    decision = await NodeApprovalPolicy().evaluate(_write_action(affected_count=0), ctx)
    assert decision.result == "approve"


async def test_node_approval_auto_if_rows_under_threshold() -> None:
    ctx = BASE_CTX.model_copy(update={"node_approval_mode": "auto_if_rows_under:100"})
    below = await NodeApprovalPolicy().evaluate(_write_action(affected_count=5), ctx)
    at_or_over = await NodeApprovalPolicy().evaluate(_write_action(affected_count=100), ctx)
    assert below.result == "allow"
    assert at_or_over.result == "approve"


# ---- aggregation (evaluate_all) ----------------------------------------------------------


async def test_evaluate_all_strictest_wins() -> None:
    ctx = BASE_CTX.model_copy(update={"node_approval_mode": "always"})
    decision = await evaluate_all(_write_action(affected_count=12_000), ctx)
    assert decision.result == "block"  # RowLimit's block beats NodeApprovalPolicy's approve


async def test_evaluate_all_non_write_action_is_allowed() -> None:
    decision = await evaluate_all(ProposedAction(kind="manual_approval"), BASE_CTX)
    assert decision == Decision(result="allow")


class _RaisingRule:
    name = "Boom"

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        raise RuntimeError("kaboom")


class _HangingRule:
    name = "Hangs"

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        await asyncio.sleep(999)
        return Decision(result="allow")  # pragma: no cover - never reached


async def test_a_raising_rule_fails_closed() -> None:
    decision = await evaluate_all(_write_action(), BASE_CTX, rules=(_RaisingRule(),))
    assert decision.result == "block"
    assert decision.reasons[0].code == "rule_error"


async def test_a_hanging_rule_times_out_and_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    import core.policy.rules as rules_module

    monkeypatch.setattr(rules_module, "RULE_TIMEOUT_SECONDS", 0.05)
    decision = await evaluate_all(_write_action(), BASE_CTX, rules=(_HangingRule(),))
    assert decision.result == "block"
    assert decision.reasons[0].code == "rule_error"


async def test_default_rules_allow_a_small_unapproved_write() -> None:
    ctx = BASE_CTX.model_copy(update={"node_approval_mode": "auto"})
    decision = await evaluate_all(_write_action(affected_count=1), ctx)
    assert decision.result == "allow"


# ---- McpWritePolicy (SPEC-013 R7) ----------------------------------------------------------


async def test_mcp_write_policy_allows_under_the_approve_limit() -> None:
    decision = await McpWritePolicy().evaluate(_write_action(affected_count=999), BASE_CTX)
    assert decision.result == "allow"


async def test_mcp_write_policy_blocks_beyond_approve_limit_though_row_limit_would_approve() -> (
    None
):
    """R7: "writes from MCP never exceed WRITE_ROW_LIMIT_APPROVE" - stricter than `RowLimit`,
    which would only ask for approval (not block) at this row count."""
    action = _write_action(affected_count=1_500)
    row_limit_decision = await RowLimit().evaluate(action, BASE_CTX)
    assert row_limit_decision.result == "approve"

    mcp_decision = await McpWritePolicy().evaluate(action, BASE_CTX)
    assert mcp_decision.result == "block"
    assert mcp_decision.reasons[0].code == "mcp_row_limit"


async def test_mcp_write_policy_ignores_non_db_write_actions() -> None:
    action = ProposedAction(kind="manual_approval", details={})
    decision = await McpWritePolicy().evaluate(action, BASE_CTX)
    assert decision.result == "allow"


async def test_mcp_write_policy_added_to_rules_makes_evaluate_all_stricter() -> None:
    ctx = BASE_CTX.model_copy(update={"node_approval_mode": "auto"})
    action = _write_action(affected_count=1_500)
    decision = await evaluate_all(action, ctx, rules=(RowLimit(), McpWritePolicy()))
    assert decision.result == "block"
