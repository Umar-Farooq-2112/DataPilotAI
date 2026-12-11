"""Confirmed rules as write-time checks (SPEC-009 R4): compiles each confirmed `rule` knowledge
item (`docs/knowledge-map/rules.md`) into a check that runs only when the write touches the
rule's table or columns, limited to the write's affected rows.

`conn` is an opaque, already-open customer-database connection (a live `psycopg.AsyncConnection`
in production, a fake with the same `cursor()`/`execute()`/`fetchall()` shape in tests) — this
module never imports `psycopg` itself (`core/connectors` is the only place that does); it is
handed the connection by `core/engine/dbcontext.py`, which already has it open inside the same
preview/apply transaction R4 requires.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from core.analyzer.rules.models import RuleType, validate_rule_params
from core.connectors.base import (
    RowDiff,
    RuleCheckResult,
    WritePreview,
    quote_ident,
    quote_qualified_name,
)

MAX_SAMPLE = 5


class ConfirmedRule:
    """One `knowledge_items` row of kind `rule`, as handed in by the caller (a plain dataclass-
    shaped view, not the ORM row itself, so this module stays free of any DB session type)."""

    def __init__(
        self,
        *,
        id: str,
        rule_type: RuleType,
        table: str,
        columns: list[str],
        params: dict[str, Any],
        soft: bool,
    ) -> None:
        self.id = id
        self.rule_type = rule_type
        self.table = table
        self.columns = columns
        self.params = params
        self.soft = soft


def _touches(rule: ConfirmedRule, write_table: str) -> bool:
    """A rule "touches" the write if its own table is the write's target, or (for
    `column_comparison`/`status_transition`, whose `params` reference other tables too) any
    table named in its params matches."""
    if rule.table == write_table:
        return True
    tables_in_params: set[str] = set()
    for key in ("left", "right", "target"):
        ref = rule.params.get(key)
        if isinstance(ref, dict) and "table" in ref:
            tables_in_params.add(ref["table"])
    history = rule.params.get("history")
    if isinstance(history, dict) and "table" in history:
        tables_in_params.add(history["table"])
    for hop in rule.params.get("via", []) or []:
        for side in ("from", "to"):
            ref = hop.get(side)
            if isinstance(ref, dict) and "table" in ref:
                tables_in_params.add(ref["table"])
    return write_table in tables_in_params


async def run_confirmed_rule_checks(
    conn: Any,
    *,
    write_table: str,
    rows: Sequence[RowDiff],
    confirmed_rules: Sequence[ConfirmedRule],
) -> tuple[RuleCheckResult, ...]:
    """R4: runs every confirmed rule that touches `write_table`, against `rows` (the preview's
    affected rows, already limited to the write; a rule needing data outside the affected set,
    e.g. `unique`'s whole-table duplicate check, queries `conn` for just that)."""
    results: list[RuleCheckResult] = []
    # A DELETE has no after-image for these row-value rules to check (SPEC-022).
    rows = [r for r in rows if r.after is not None]
    for rule in confirmed_rules:
        if not _touches(rule, write_table):
            continue
        checker = _CHECKERS.get(rule.rule_type)
        if checker is None:
            continue
        results.append(await checker(conn, rule, rows))
    return tuple(results)


def _ok(rule: ConfirmedRule) -> RuleCheckResult:
    return RuleCheckResult(rule_id=rule.id, rule_type=rule.rule_type, soft=rule.soft, ok=True)


def _violation(rule: ConfirmedRule, violations: list[Any], message: str) -> RuleCheckResult:
    return RuleCheckResult(
        rule_id=rule.id,
        rule_type=rule.rule_type,
        soft=rule.soft,
        ok=False,
        violations_count=len(violations),
        sample=tuple(violations[:MAX_SAMPLE]),
        message=message,
    )


def _after(row: RowDiff) -> dict[str, Any]:
    if row.after is None:  # unreachable: run_rule_checks drops DELETE rows first
        raise ValueError("row has no after-image")
    return row.after


def _column(rule: ConfirmedRule, index: int = 0) -> str:
    return rule.columns[index]


async def _check_allowed_values(
    conn: Any, rule: ConfirmedRule, rows: Sequence[RowDiff]
) -> RuleCheckResult:
    params = validate_rule_params("allowed_values", rule.params)
    values = set(params.values)  # type: ignore[attr-defined]
    column = _column(rule)
    violations = [
        _after(row).get(column)
        for row in rows
        if _after(row).get(column) is not None and _after(row).get(column) not in values
    ]
    if not violations:
        return _ok(rule)
    return _violation(rule, violations, f"{column} holds a value outside its allowed set")


async def _check_range(conn: Any, rule: ConfirmedRule, rows: Sequence[RowDiff]) -> RuleCheckResult:
    params = validate_rule_params("range", rule.params)
    column = _column(rule)
    lo = params.min  # type: ignore[attr-defined]
    hi = params.max  # type: ignore[attr-defined]
    exclusive = params.min_exclusive  # type: ignore[attr-defined]
    violations = []
    for row in rows:
        value = _after(row).get(column)
        if value is None or not isinstance(value, (int, float)):
            continue
        if lo is not None and (value <= lo if exclusive else value < lo):
            violations.append(value)
        elif hi is not None and value > hi:
            violations.append(value)
    if not violations:
        return _ok(rule)
    return _violation(rule, violations, f"{column} is outside its confirmed range")


async def _check_not_null(
    conn: Any, rule: ConfirmedRule, rows: Sequence[RowDiff]
) -> RuleCheckResult:
    params = validate_rule_params("not_null", rule.params)
    column = _column(rule)
    when = params.when  # type: ignore[attr-defined]
    violations = []
    for row in rows:
        if when is not None and _after(row).get(when.column) not in when.in_:
            continue
        if _after(row).get(column) is None:
            violations.append(row.pk)
    if not violations:
        return _ok(rule)
    return _violation(rule, violations, f"{column} is null where it must always be present")


async def _check_unique(conn: Any, rule: ConfirmedRule, rows: Sequence[RowDiff]) -> RuleCheckResult:
    params = validate_rule_params("unique", rule.params)
    columns: list[str] = params.columns  # type: ignore[attr-defined]
    candidates = [tuple(_after(row).get(c) for c in columns) for row in rows]
    candidates = [c for c in candidates if all(v is not None for v in c)]
    if not candidates:
        return _ok(rule)

    # Two layers: duplicates *within* this write's own affected rows, and duplicates against the
    # rest of the table (the whole-table check R4 calls for), both bounded to the candidate
    # values so the query cost scales with the write, not the table.
    seen: dict[tuple[Any, ...], int] = {}
    in_batch_violations = []
    for value in candidates:
        seen[value] = seen.get(value, 0) + 1
        if seen[value] > 1:
            in_batch_violations.append(value)

    where_cols = " AND ".join(f"{c} = %s" for c in columns)
    # shortcut: the whole-table half of the uniqueness check queries one candidate value tuple
    # at a time (simpler SQL, still bounded by the write's own affected-row count); upgrade to a
    # single batched IN-list query if this becomes a hot path.
    table_violations = []
    async with conn.cursor() as cur:
        for value in set(candidates):
            await cur.execute(
                f"SELECT count(*) FROM {quote_qualified_name(rule.table)} WHERE {where_cols}",
                value,  # noqa: S608
            )
            row = await cur.fetchone()
            count = row[0] if row else 0
            if count > 1:
                table_violations.append(value)
    violations = in_batch_violations + [v for v in table_violations if v not in in_batch_violations]
    if not violations:
        return _ok(rule)
    return _violation(rule, violations, f"{', '.join(columns)} is no longer unique")


async def _check_status_transition(
    conn: Any, rule: ConfirmedRule, rows: Sequence[RowDiff]
) -> RuleCheckResult:
    params = validate_rule_params("status_transition", rule.params)
    column = params.target.column  # type: ignore[attr-defined]
    allowed = {tuple(pair) for pair in params.allowed}  # type: ignore[attr-defined]
    violations = []
    for row in rows:
        if row.before is None:
            continue  # an INSERT has no prior status to transition from
        before_value = row.before.get(column)
        after_value = _after(row).get(column)
        if before_value == after_value:
            continue
        if (before_value, after_value) not in allowed:
            violations.append({"pk": row.pk, "from": before_value, "to": after_value})
    if not violations:
        return _ok(rule)
    return _violation(rule, violations, f"{column} moved along a transition that is not allowed")


async def _check_column_comparison(
    conn: Any, rule: ConfirmedRule, rows: Sequence[RowDiff]
) -> RuleCheckResult:
    params = validate_rule_params("column_comparison", rule.params)
    left = params.left  # type: ignore[attr-defined]
    right = params.right  # type: ignore[attr-defined]
    op = params.op  # type: ignore[attr-defined]
    via = params.via  # type: ignore[attr-defined]

    ops: dict[str, Callable[[Any, Any], bool]] = {
        "<=": lambda a, b: a <= b,
        "<": lambda a, b: a < b,
        ">=": lambda a, b: a >= b,
        ">": lambda a, b: a > b,
        "==": lambda a, b: a == b,
    }
    compare = ops[op]

    if not via and left.table == right.table == rule.table:
        violations = []
        for row in rows:
            left_value = _after(row).get(left.column)
            right_value = _after(row).get(right.column)
            if left_value is None or right_value is None:
                continue
            if not compare(left_value, right_value):
                violations.append({"pk": row.pk, "left": left_value, "right": right_value})
        if not violations:
            return _ok(rule)
        return _violation(rule, violations, f"{left.column} {op} {right.column} does not hold")

    # Cross-table (`via` a relationship): the side matching the write's own table is already in
    # `rows`; the other side needs a join, bounded to this write's affected keys.
    local, other, local_is_left = (
        (left, right, True) if left.table == rule.table else (right, left, False)
    )
    join_sql, join_params = _build_hop_join(via, local.table)
    violations = []
    async with conn.cursor() as cur:
        for row in rows:
            pk_clause = " AND ".join(f"{quote_ident(col)} = %s" for col in row.pk)
            await cur.execute(
                f"SELECT {quote_qualified_name(other.table)}.{quote_ident(other.column)} "
                f"FROM {quote_qualified_name(local.table)} {join_sql} "
                f"WHERE {pk_clause}",  # noqa: S608
                (*join_params, *row.pk.values()),
            )
            fetched = await cur.fetchone()
            if fetched is None:
                continue
            other_value = fetched[0]
            local_value = _after(row).get(local.column)
            if local_value is None or other_value is None:
                continue
            a, b = (local_value, other_value) if local_is_left else (other_value, local_value)
            if not compare(a, b):
                violations.append({"pk": row.pk, "left": a, "right": b})
    if not violations:
        return _ok(rule)
    return _violation(rule, violations, f"{left.column} {op} {right.column} does not hold")


def _build_hop_join(via: Sequence[Any], start_table: str) -> tuple[str, tuple[Any, ...]]:
    clauses = []
    table = quote_qualified_name(start_table)
    for hop in via:
        hop_table = quote_qualified_name(hop.to.table)
        clauses.append(
            f"JOIN {hop_table} ON {table}.{quote_ident(hop.from_.column)} = "
            f"{hop_table}.{quote_ident(hop.to.column)}"
        )
        table = hop_table
    return " ".join(clauses), ()


_Checker = Callable[[Any, ConfirmedRule, Sequence[RowDiff]], Awaitable[RuleCheckResult]]

_CHECKERS: dict[str, _Checker] = {
    "allowed_values": _check_allowed_values,
    "range": _check_range,
    "not_null": _check_not_null,
    "unique": _check_unique,
    "status_transition": _check_status_transition,
    "column_comparison": _check_column_comparison,
}


async def preview_rule_checker(
    conn: Any, preview: WritePreview, *, confirmed_rules: Sequence[ConfirmedRule]
) -> tuple[RuleCheckResult, ...]:
    """The `RuleChecker` callable `core/connectors/base.py` declares, wired into
    `preview_write`/`apply_write` by `core/engine/dbcontext.py` with `confirmed_rules` already
    bound via a partial/closure."""
    return await run_confirmed_rule_checks(
        conn, write_table=preview.table, rows=list(preview.rows), confirmed_rules=confirmed_rules
    )


__all__ = [
    "ConfirmedRule",
    "run_confirmed_rule_checks",
    "preview_rule_checker",
]
