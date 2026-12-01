"""Unit tests for `core.practice.select` (R3): table selection from SQL, FK closure and the
`PRACTICE_MAX_TABLES` cap. All pure/DB-free fixtures."""

import pytest

from core.connectors.base import (
    ForeignKeySnapshot,
    PrimaryKeySnapshot,
    SchemaSnapshot,
    TableSnapshot,
)
from core.policy.rule_checks import ConfirmedRule
from core.practice.select import (
    TableLimitExceeded,
    fk_closure,
    rule_tables,
    select_tables,
    tables_referenced_by_sql,
)


def _table(name: str, *, fks: tuple[ForeignKeySnapshot, ...] = ()) -> TableSnapshot:
    return TableSnapshot(
        schema_name="public",
        name=name,
        kind="table",
        columns=(),
        primary_key=PrimaryKeySnapshot(name=f"pk_{name}", columns=("id",)),
        foreign_keys=fks,
    )


def _fk(name: str, ref_table: str) -> ForeignKeySnapshot:
    return ForeignKeySnapshot(
        name=name,
        columns=("ref_id",),
        referenced_schema="public",
        referenced_table=ref_table,
        referenced_columns=("id",),
    )


def test_tables_referenced_by_sql_select() -> None:
    assert tables_referenced_by_sql("SELECT * FROM public.orders WHERE id = :id") == frozenset(
        {"public.orders"}
    )


def test_tables_referenced_by_sql_defaults_to_public_schema() -> None:
    assert tables_referenced_by_sql("SELECT * FROM orders") == frozenset({"public.orders"})


def test_tables_referenced_by_sql_write_statement() -> None:
    sql = "UPDATE orders SET status = 'done' WHERE order_id = :id"
    assert tables_referenced_by_sql(sql) == frozenset({"public.orders"})


def test_tables_referenced_by_sql_unparseable_returns_empty() -> None:
    assert tables_referenced_by_sql("not sql at all (((") == frozenset()


def test_fk_closure_depth_1_follows_outgoing_and_incoming_fks() -> None:
    orders = _table("orders", fks=(_fk("fk_customer", "customers"),))
    customers = _table("customers")
    line_items = _table("line_items", fks=(_fk("fk_order", "orders"),))
    snapshot = SchemaSnapshot(schemas=("public",), tables=(orders, customers, line_items))

    closed = fk_closure(frozenset({"public.orders"}), snapshot, depth=1)
    assert closed == frozenset({"public.orders", "public.customers", "public.line_items"})


def test_fk_closure_depth_0_is_a_no_op() -> None:
    orders = _table("orders", fks=(_fk("fk_customer", "customers"),))
    customers = _table("customers")
    snapshot = SchemaSnapshot(schemas=("public",), tables=(orders, customers))
    closed = fk_closure(frozenset({"public.orders"}), snapshot, depth=0)
    assert closed == frozenset({"public.orders"})


def test_fk_closure_stops_growing_once_no_new_neighbors() -> None:
    a = _table("a", fks=(_fk("fk_b", "b"),))
    b = _table("b", fks=(_fk("fk_c", "c"),))
    c = _table("c")
    snapshot = SchemaSnapshot(schemas=("public",), tables=(a, b, c))
    # depth=5 should still only reach the full chain, never error or loop forever
    closed = fk_closure(frozenset({"public.a"}), snapshot, depth=5)
    assert closed == frozenset({"public.a", "public.b", "public.c"})


def test_rule_tables_includes_history_table_referenced_by_params() -> None:
    rule = ConfirmedRule(
        id="ki_1",
        rule_type="status_transition",
        table="public.orders",
        columns=["status"],
        params={"history": {"table": "order_status_history"}},
        soft=False,
    )
    extra = rule_tables(frozenset({"public.orders"}), [rule])
    assert "order_status_history" in extra


def test_rule_tables_ignores_rules_on_unselected_tables() -> None:
    rule = ConfirmedRule(
        id="ki_1", rule_type="unique", table="unrelated_table", columns=[], params={}, soft=False
    )
    assert rule_tables(frozenset({"public.orders"}), [rule]) == frozenset()


def test_select_tables_raises_when_over_the_limit() -> None:
    orders = _table("orders", fks=(_fk("fk_customer", "customers"),))
    customers = _table("customers")
    snapshot = SchemaSnapshot(schemas=("public",), tables=(orders, customers))
    with pytest.raises(TableLimitExceeded) as excinfo:
        select_tables(
            sql_statements=["SELECT * FROM orders"], snapshot=snapshot, max_tables=1
        )
    assert excinfo.value.limit == 1
    assert "public.orders" in excinfo.value.tables


def test_select_tables_returns_sorted_closure() -> None:
    orders = _table("orders", fks=(_fk("fk_customer", "customers"),))
    customers = _table("customers")
    snapshot = SchemaSnapshot(schemas=("public",), tables=(orders, customers))
    selection = select_tables(
        sql_statements=["SELECT * FROM orders"], snapshot=snapshot, max_tables=10
    )
    assert selection.tables == ("public.customers", "public.orders")
