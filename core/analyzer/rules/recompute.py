"""Recomputes a rule's evidence against the live connection after a user edits its params (SPEC-008
R10 AC9): dispatches to the same miner's check query and evaluation logic `kb_rules` uses, so an
edited rule is checked exactly the same way a freshly-mined one would be."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from core.analyzer.queries import BoundedQueryBuilder, QueryExecutor, select_from
from core.analyzer.rules import miners
from core.analyzer.rules.models import (
    AllowedValuesParams,
    ColumnComparisonParams,
    NotNullParams,
    RangeParams,
    RuleEvidence,
    RuleType,
    validate_rule_params,
)


class UnsupportedRecompute(ValueError):
    """Raised when a rule type/shape can't be recomputed from params alone (needs cross-table
    join context this function doesn't have: a `column_comparison` across two tables, or one with
    `via` hops)."""


def _row(result: Any) -> dict[str, Any]:
    names = [c.name for c in result.columns]
    if not result.rows:
        return {}
    return dict(zip(names, result.rows[0], strict=True))


def _evidence(violations: int, support: int) -> RuleEvidence:
    violation_rate = violations / support if support else 0.0
    return RuleEvidence(
        support=support,
        violations=violations,
        violation_rate=violation_rate,
        checked_at=datetime.now(UTC),
    )


async def recompute_evidence(
    executor: QueryExecutor,
    settings: Any,
    *,
    rule_type: RuleType,
    table: str,
    columns: list[str],
    params: dict[str, Any],
    estimated_rows: int,
) -> RuleEvidence:
    """Validates `params` against its model first (raises `InvalidRuleParams`, R10's 422), then
    re-runs the matching bounded check query. Supports `range`/`unique`/`not_null`/
    `allowed_values` and same-table `column_comparison`; a cross-table `column_comparison` or one
    with `via` hops raises `UnsupportedRecompute` (the edit is still saved with its prior evidence
    stale-marked by the caller, since recomputing it needs join context this function doesn't have
    from `params` alone)."""
    validated = validate_rule_params(rule_type, params)
    builder = BoundedQueryBuilder(executor=executor, settings=settings)
    plan = builder.plan(table, estimated_rows=estimated_rows)

    if rule_type == "range":
        assert isinstance(validated, RangeParams)
        range_candidate = miners.RangeCandidate(
            table=table,
            column=columns[0],
            bound=validated.min if validated.min is not None else 0,
            min_exclusive=validated.min_exclusive,
            also_cap_100=validated.max == 100,
        )
        row = _row(await builder.run(miners.build_range_check_query(plan, range_candidate)))
        return _evidence(int(row.get("violations") or 0), int(row.get("support") or 0))

    if rule_type == "unique":
        unique_candidate = miners.UniqueCandidate(table=table, columns=columns)
        row = _row(await builder.run(miners.build_unique_check_query(plan, unique_candidate)))
        total = int(row.get("total") or 0)
        distinct = int(row.get("distinct_count") or 0)
        return _evidence(max(0, total - distinct), total)

    if rule_type == "not_null":
        assert isinstance(validated, NotNullParams)
        not_null_candidate = miners.NotNullCandidate(
            table=table,
            column=columns[0],
            when_column=validated.when.column if validated.when else None,
            when_value=validated.when.in_[0] if validated.when else None,
        )
        row = _row(await builder.run(miners.build_not_null_check_query(plan, not_null_candidate)))
        return _evidence(int(row.get("violations") or 0), int(row.get("support") or 0))

    if rule_type == "allowed_values":
        assert isinstance(validated, AllowedValuesParams)
        quoted = f'"{columns[0]}"'
        row = _row(
            await builder.run(
                select_from(
                    plan,
                    f"count(*) FILTER (WHERE NOT ({quoted} = ANY(:allowed))) AS violations, "
                    "count(*) AS support",
                    where=f"{quoted} IS NOT NULL",
                    params={"allowed": list(validated.values)},
                )
            )
        )
        return _evidence(int(row.get("violations") or 0), int(row.get("support") or 0))

    if rule_type == "column_comparison":
        assert isinstance(validated, ColumnComparisonParams)
        if validated.via or validated.left.table != validated.right.table:
            raise UnsupportedRecompute("recompute only supports a same-table column_comparison")
        comparison_candidate = miners.ColumnComparisonCandidate(
            left_table=validated.left.table,
            left_column=validated.left.column,
            op=validated.op,
            right_table=validated.right.table,
            right_column=validated.right.column,
        )
        row = _row(
            await builder.run(miners.build_column_comparison_query(plan, comparison_candidate))
        )
        return _evidence(int(row.get("violations") or 0), int(row.get("support") or 0))

    raise UnsupportedRecompute(f"recompute does not support {rule_type!r}")


__all__ = ["UnsupportedRecompute", "recompute_evidence"]
