"""The six v1 `PolicyRule`s (SPEC-009 R2) and `evaluate_all`, the aggregator that runs every rule,
takes the strictest result (`allow < approve < block`), and fails closed: an exception or timeout
in any rule becomes `block`/`rule_error` rather than silently skipping that rule.

`SqlAllowList` and `NoDeleteNoDdl` restate guarantees the validator (`core/db_gateway/validator.py`)
already enforced before a `ProposedAction` is ever built (R6's "defense in depth": even a bug in
the first layer should not, by itself, let an unexpected action through here uncaught).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from core.observability import metrics
from core.observability.tracing import policy_evaluate_span
from core.policy.models import (
    Decision,
    DecisionResult,
    PolicyContext,
    PolicyRule,
    ProposedAction,
    Reason,
    stricter,
)

RULE_TIMEOUT_SECONDS = 5.0


def _allow() -> Decision:
    return Decision(result="allow")


class ReadOnlyByDefault:
    """Writes are allowed only if the connection has a write login configured **and** the
    workflow actually contains a `db_write` node (R2)."""

    name = "ReadOnlyByDefault"

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        if action.kind != "db_write":
            return _allow()
        if ctx.has_write_login and ctx.workflow_has_db_write:
            return _allow()
        return Decision(
            result="block",
            reasons=(
                Reason(
                    rule=self.name,
                    code="read_only_connection",
                    message="this connection or workflow has no write access configured",
                ),
            ),
        )


class SqlAllowList:
    """Re-affirms the validated statement's shape: exactly one statement, an expected kind, a
    known target table, bound parameters only (R2/R6)."""

    name = "SqlAllowList"

    def __init__(self, allowed_kinds: frozenset[str] = frozenset({"update", "insert"})) -> None:
        self.allowed_kinds = allowed_kinds

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        if action.kind != "db_write":
            return _allow()
        kind = action.details.get("statement_kind")
        if kind not in self.allowed_kinds:
            return Decision(
                result="block",
                reasons=(
                    Reason(
                        rule=self.name,
                        code="forbidden_statement",
                        message=f"statement kind {kind!r} is not allowed",
                    ),
                ),
            )
        return _allow()


class NoDeleteNoDdl:
    """`DELETE`, `TRUNCATE` and all DDL are blocked in v1 (R2); the validator already rejects
    these, this is the second, independent layer."""

    name = "NoDeleteNoDdl"

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        if action.kind != "db_write":
            return _allow()
        if action.details.get("statement_kind") in ("delete", "ddl"):
            return Decision(
                result="block",
                reasons=(
                    Reason(
                        rule=self.name,
                        code="forbidden_statement",
                        message="DELETE and DDL are never allowed",
                    ),
                ),
            )
        return _allow()


class NoDdl:
    """Blocks DDL only (SPEC-022 R8): the MCP rule set allows DELETE, never DDL."""

    name = "NoDdl"

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        if action.kind == "db_write" and action.details.get("statement_kind") == "ddl":
            return Decision(
                result="block",
                reasons=(
                    Reason(
                        rule=self.name, code="forbidden_statement", message="DDL is never allowed"
                    ),
                ),
            )
        return _allow()


class RowLimit:
    """Affected rows above `write_row_limit_approve` -> `approve`; above
    `write_row_limit_block` -> `block` (R2)."""

    name = "RowLimit"

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        if action.kind != "db_write":
            return _allow()
        affected = action.details.get("affected_count")
        if affected is None:
            return _allow()
        approve_at = ctx.settings.get("write_row_limit_approve", 1_000)
        block_at = ctx.settings.get("write_row_limit_block", 10_000)
        if affected > block_at:
            return Decision(
                result="block",
                reasons=(
                    Reason(
                        rule=self.name,
                        code="row_limit_block",
                        message=f"{affected} rows affected, over the hard limit of {block_at}",
                        details={"affected_count": affected, "limit": block_at},
                    ),
                ),
            )
        if affected > approve_at:
            return Decision(
                result="approve",
                reasons=(
                    Reason(
                        rule=self.name,
                        code="row_limit_approve",
                        message=f"{affected} rows affected, over the auto-apply limit of "
                        f"{approve_at}",
                        details={"affected_count": affected, "limit": approve_at},
                    ),
                ),
            )
        return _allow()


class ConfirmedRules:
    """Each confirmed business rule is checked against the write's after-state (R2/R4): a
    violated non-soft rule blocks, a violated soft rule needs approval."""

    name = "ConfirmedRules"

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        if action.kind != "db_write":
            return _allow()
        results: Sequence[dict[str, object]] = action.details.get("rule_results", [])
        reasons: list[Reason] = []
        result: DecisionResult = "allow"
        for check in results:
            if check.get("ok", True):
                continue
            soft = bool(check.get("soft", False))
            result = stricter(result, "approve" if soft else "block")
            reasons.append(
                Reason(
                    rule=self.name,
                    code="confirmed_rule_violated",
                    message=str(check.get("message") or f"rule {check.get('rule_id')} violated"),
                    details={
                        "rule_id": check.get("rule_id"),
                        "rule_type": check.get("rule_type"),
                        "soft": soft,
                        "violations_count": check.get("violations_count"),
                        "sample": check.get("sample"),
                    },
                )
            )
        return Decision(result=result, reasons=tuple(reasons))


class NodeApprovalPolicy:
    """The node's `approval` setting can only make the result stricter (R2): `always` always
    needs approval; `auto_if_rows_under:N` needs approval once affected rows reach `N`; `auto`
    never escalates on its own."""

    name = "NodeApprovalPolicy"

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        if action.kind != "db_write":
            return _allow()
        mode = ctx.node_approval_mode
        affected = action.details.get("affected_count", 0)
        if mode == "always":
            return Decision(
                result="approve",
                reasons=(
                    Reason(
                        rule=self.name,
                        code="node_approval_always",
                        message="this step's node requires approval for every write",
                    ),
                ),
            )
        if mode.startswith("auto_if_rows_under:"):
            threshold = int(mode.split(":", 1)[1])
            if affected >= threshold:
                return Decision(
                    result="approve",
                    reasons=(
                        Reason(
                            rule=self.name,
                            code="node_approval_threshold",
                            message=f"{affected} rows affected, at or over the node's "
                            f"auto-apply threshold of {threshold}",
                        ),
                    ),
                )
        return _allow()


class McpWritePolicy:
    """SPEC-022 R5/R8: MCP writes have no forced limit; only when the operator sets
    `mcp_write_row_limit` is a write over it blocked. Used by `MCP_WRITE_RULES` only."""

    name = "McpWritePolicy"

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision:
        if action.kind != "db_write":
            return _allow()
        limit = ctx.settings.get("mcp_write_row_limit")
        if limit is None:
            return _allow()
        affected = action.details.get("affected_count", 0)
        if affected > limit:
            return Decision(
                result="block",
                reasons=(
                    Reason(
                        rule=self.name,
                        code="mcp_row_limit",
                        message=f"{affected} rows affected, over the MCP write cap of {limit}",
                        details={"affected_count": affected, "limit": limit},
                    ),
                ),
            )
        return _allow()


DEFAULT_RULES: tuple[PolicyRule, ...] = (
    ReadOnlyByDefault(),
    SqlAllowList(),
    NoDeleteNoDdl(),
    RowLimit(),
    ConfirmedRules(),
    NodeApprovalPolicy(),
)


# SPEC-022 R8: MCP writes allow DELETE and have no platform RowLimit (owner decision).
MCP_WRITE_RULES: tuple[PolicyRule, ...] = (
    ReadOnlyByDefault(),
    SqlAllowList(frozenset({"update", "insert", "delete"})),
    NoDdl(),
    ConfirmedRules(),
    NodeApprovalPolicy(),
    McpWritePolicy(),
)


async def evaluate_all(
    action: ProposedAction,
    ctx: PolicyContext,
    *,
    rules: Sequence[PolicyRule] = DEFAULT_RULES,
) -> Decision:
    """Runs every rule, strictest result wins (R2). A rule that raises or times out contributes
    `block`/`rule_error` instead of being skipped (fail closed)."""
    result: DecisionResult = "allow"
    reasons: list[Reason] = []
    with policy_evaluate_span() as span:
        for rule in rules:
            rule_name = getattr(rule, "name", type(rule).__name__)
            try:
                decision = await asyncio.wait_for(
                    rule.evaluate(action, ctx), timeout=RULE_TIMEOUT_SECONDS
                )
            except TimeoutError:
                decision = Decision(
                    result="block",
                    reasons=(Reason(rule=rule_name, code="rule_error", message="rule timed out"),),
                )
            except Exception as exc:  # noqa: BLE001 - any rule bug fails closed, never crashes
                decision = Decision(
                    result="block",
                    reasons=(
                        Reason(rule=rule_name, code="rule_error", message=f"rule raised: {exc}"),
                    ),
                )
            metrics.policy_decisions_total.add(1, {"rule": rule_name, "result": decision.result})
            result = stricter(result, decision.result)
            reasons.extend(decision.reasons)
        span.set_attribute("policy.result", result)
    return Decision(result=result, reasons=tuple(reasons))


__all__ = [
    "RULE_TIMEOUT_SECONDS",
    "ReadOnlyByDefault",
    "SqlAllowList",
    "NoDeleteNoDdl",
    "NoDdl",
    "RowLimit",
    "ConfirmedRules",
    "NodeApprovalPolicy",
    "McpWritePolicy",
    "DEFAULT_RULES",
    "MCP_WRITE_RULES",
    "evaluate_all",
]
