"""Confirmed-rule checks (SPEC-009 R4, acceptance #2): one test per rule type, hard violation
blocks (`ok=False, soft=False`), soft violation still reports (`soft=True`)."""

from __future__ import annotations

from typing import Any

from core.connectors.base import RowDiff
from core.policy.rule_checks import ConfirmedRule, run_confirmed_rule_checks


class FakeCursor:
    def __init__(self, fetchone_results: list[Any]) -> None:
        self._results = fetchone_results
        self.executed: list[tuple[str, Any]] = []

    async def __aenter__(self) -> FakeCursor:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def execute(self, sql: str, params: Any = None) -> None:
        self.executed.append((sql, params))

    async def fetchone(self) -> Any:
        return self._results.pop(0) if self._results else None


class FakeConn:
    def __init__(self, fetchone_results: list[Any] | None = None) -> None:
        self._results = fetchone_results or []

    def cursor(self) -> FakeCursor:
        return FakeCursor(list(self._results))


def _rule(**kwargs: Any) -> ConfirmedRule:
    base = {"id": "ki_1", "columns": [], "soft": False, "params": {}}
    base.update(kwargs)
    return ConfirmedRule(**base)


def _row(pk: dict[str, Any], before: dict[str, Any] | None, after: dict[str, Any]) -> RowDiff:
    return RowDiff(pk=pk, before=before, after=after)


async def test_allowed_values_violation() -> None:
    rule = _rule(
        rule_type="allowed_values",
        table="public.orders",
        columns=["status"],
        params={"values": ["new", "shipped"]},
    )
    rows = [_row({"order_id": 1}, {"status": "new"}, {"status": "bogus"})]
    results = await run_confirmed_rule_checks(
        FakeConn(), write_table="public.orders", rows=rows, confirmed_rules=[rule]
    )
    assert results[0].ok is False
    assert results[0].soft is False
    assert results[0].violations_count == 1


async def test_range_violation_is_soft() -> None:
    rule = _rule(
        rule_type="range",
        table="public.orders",
        columns=["amount"],
        params={"min": 0},
        soft=True,
    )
    rows = [_row({"order_id": 1}, None, {"amount": -5})]
    results = await run_confirmed_rule_checks(
        FakeConn(), write_table="public.orders", rows=rows, confirmed_rules=[rule]
    )
    assert results[0].ok is False
    assert results[0].soft is True


async def test_not_null_conditional_violation() -> None:
    rule = _rule(
        rule_type="not_null",
        table="public.orders",
        columns=["shipped_at"],
        params={"when": {"column": "status", "in": ["shipped"]}},
    )
    rows = [
        _row({"order_id": 1}, None, {"status": "shipped", "shipped_at": None}),
        _row({"order_id": 2}, None, {"status": "new", "shipped_at": None}),
    ]
    results = await run_confirmed_rule_checks(
        FakeConn(), write_table="public.orders", rows=rows, confirmed_rules=[rule]
    )
    assert results[0].violations_count == 1


async def test_unique_violation_within_batch() -> None:
    rule = _rule(
        rule_type="unique",
        table="public.orders",
        columns=["external_ref"],
        params={"columns": ["external_ref"]},
    )
    rows = [
        _row({"order_id": 1}, None, {"external_ref": "A1"}),
        _row({"order_id": 2}, None, {"external_ref": "A1"}),
    ]
    results = await run_confirmed_rule_checks(
        FakeConn(fetchone_results=[(1,)]),
        write_table="public.orders",
        rows=rows,
        confirmed_rules=[rule],
    )
    assert results[0].ok is False
    assert results[0].violations_count >= 1


async def test_unique_violation_against_whole_table() -> None:
    rule = _rule(
        rule_type="unique",
        table="public.orders",
        columns=["external_ref"],
        params={"columns": ["external_ref"]},
    )
    rows = [_row({"order_id": 1}, None, {"external_ref": "A1"})]
    results = await run_confirmed_rule_checks(
        FakeConn(fetchone_results=[(2,)]),  # the table already has another row with this value
        write_table="public.orders",
        rows=rows,
        confirmed_rules=[rule],
    )
    assert results[0].ok is False


async def test_status_transition_violation() -> None:
    rule = _rule(
        rule_type="status_transition",
        table="public.orders",
        columns=[],
        params={
            "history": {
                "table": "public.orders",
                "entity_column": "order_id",
                "time_column": "t",
                "status_column": "status",
            },
            "target": {"table": "public.orders", "column": "status"},
            "allowed": [["new", "shipped"], ["shipped", "delivered"]],
        },
    )
    rows = [_row({"order_id": 1}, {"status": "delivered"}, {"status": "new"})]
    results = await run_confirmed_rule_checks(
        FakeConn(), write_table="public.orders", rows=rows, confirmed_rules=[rule]
    )
    assert results[0].ok is False


async def test_status_transition_ignores_insert_with_no_before() -> None:
    rule = _rule(
        rule_type="status_transition",
        table="public.orders",
        columns=[],
        params={
            "history": {
                "table": "public.orders",
                "entity_column": "order_id",
                "time_column": "t",
                "status_column": "status",
            },
            "target": {"table": "public.orders", "column": "status"},
            "allowed": [["new", "shipped"]],
        },
    )
    rows = [_row({"order_id": 1}, None, {"status": "anything"})]
    results = await run_confirmed_rule_checks(
        FakeConn(), write_table="public.orders", rows=rows, confirmed_rules=[rule]
    )
    assert results[0].ok is True


async def test_column_comparison_same_table_violation() -> None:
    rule = _rule(
        rule_type="column_comparison",
        table="public.orders",
        columns=[],
        params={
            "left": {"table": "public.orders", "column": "paid_at"},
            "op": "<=",
            "right": {"table": "public.orders", "column": "shipped_at"},
        },
    )
    rows = [_row({"order_id": 1}, None, {"paid_at": 10, "shipped_at": 5})]
    results = await run_confirmed_rule_checks(
        FakeConn(), write_table="public.orders", rows=rows, confirmed_rules=[rule]
    )
    assert results[0].ok is False


async def test_rule_on_unrelated_table_is_skipped() -> None:
    rule = _rule(
        rule_type="allowed_values",
        table="public.products",
        columns=["currency"],
        params={"values": ["usd"]},
    )
    results = await run_confirmed_rule_checks(
        FakeConn(), write_table="public.orders", rows=[], confirmed_rules=[rule]
    )
    assert results == ()


async def test_passing_rule_reports_ok() -> None:
    rule = _rule(
        rule_type="allowed_values",
        table="public.orders",
        columns=["status"],
        params={"values": ["new"]},
    )
    rows = [_row({"order_id": 1}, None, {"status": "new"})]
    results = await run_confirmed_rule_checks(
        FakeConn(), write_table="public.orders", rows=rows, confirmed_rules=[rule]
    )
    assert results[0].ok is True
