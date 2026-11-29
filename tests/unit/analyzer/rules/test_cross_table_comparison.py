"""Unit tests for the cross-table `column_comparison` candidate generators added to
`core/analyzer/rules/miners.py` (SPEC-008 R7): one-hop via a declared/inferred relationship, and
"sibling" tables sharing a parent (e.g. `shipments`/`payments` both referencing `orders`)."""

from __future__ import annotations

from core.analyzer.profiling import ColumnKind, ColumnProfile, TableProfile
from core.analyzer.relationships import Relationship
from core.analyzer.rules import miners
from core.connectors.base import TableSnapshot


def _profile(table: str, columns: list[ColumnProfile], money: list[str]) -> TableProfile:
    return TableProfile(
        table=table,
        estimated_rows=1000,
        approximate=False,
        columns=columns,
        candidate_timestamp_column=None,
        candidate_status_columns=[],
        candidate_money_columns=money,
    )


def _col(name: str, kind: ColumnKind = "numeric") -> ColumnProfile:
    return ColumnProfile(
        name=name, kind=kind, null_rate=0.0, distinct_count=10, distinct_count_approximate=False
    )


def _table(name: str, column_names: tuple[str, ...] = ()) -> TableSnapshot:
    from core.connectors.base import ColumnSnapshot

    columns = tuple(
        ColumnSnapshot(
            name=c,
            data_type="timestamp" if c.endswith("_at") else "text",
            nullable=True,
            has_default=False,
            is_identity=False,
            is_generated=False,
        )
        for c in column_names
    )
    return TableSnapshot(schema_name="public", name=name, kind="table", columns=columns)


def test_same_table_pair_proposes_both_directions() -> None:
    profile = _profile("public.payments", [_col("amount"), _col("fee")], money=["amount", "fee"])
    candidates = miners.candidates_same_table_comparison(profile)
    pairs = {(c.left_column, c.op, c.right_column) for c in candidates}
    assert ("amount", "<=", "fee") in pairs
    assert ("fee", "<=", "amount") in pairs


def test_direct_relationship_proposes_one_hop_join() -> None:
    refunds = _table("refunds")
    payments = _table("payments")
    rel = Relationship(
        source="declared",
        child_table="public.refunds",
        child_columns=["payment_id"],
        parent_table="public.payments",
        parent_columns=["id"],
        confidence=1.0,
    )
    profiles = {
        "public.refunds": _profile("public.refunds", [_col("amount")], money=["amount"]),
        "public.payments": _profile("public.payments", [_col("amount")], money=["amount"]),
    }
    candidates = miners.candidates_cross_table_comparison([refunds, payments], [rel], profiles)
    assert any(
        c.left_table == "public.refunds"
        and c.right_table == "public.payments"
        and "JOIN" in (c.join_sql or "")
        for c in candidates
    )


def test_sibling_tables_share_parent_join_directly() -> None:
    shipments = _table("shipments", ("order_id", "shipped_at"))
    payments = _table("payments", ("order_id", "paid_at"))
    orders = _table("orders", ("id",))
    rel_a = Relationship(
        source="declared",
        child_table="public.shipments",
        child_columns=["order_id"],
        parent_table="public.orders",
        parent_columns=["id"],
        confidence=1.0,
    )
    rel_b = Relationship(
        source="declared",
        child_table="public.payments",
        child_columns=["order_id"],
        parent_table="public.orders",
        parent_columns=["id"],
        confidence=1.0,
    )
    profiles = {
        "public.shipments": _profile("public.shipments", [_col("shipped_at", "date")], money=[]),
        "public.payments": _profile("public.payments", [_col("paid_at", "date")], money=[]),
        "public.orders": _profile("public.orders", [], money=[]),
    }
    candidates = miners.candidates_cross_table_comparison(
        [shipments, payments, orders], [rel_a, rel_b], profiles
    )
    joins = [c.join_sql or "" for c in candidates]
    assert any(
        "public.shipments" in j and "public.payments" in j and "orders" not in j for j in joins
    )
