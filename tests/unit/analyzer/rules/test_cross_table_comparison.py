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
    table = _table("payments", ("amount", "fee"))
    candidates = miners.candidates_same_table_comparison(table, profile)
    pairs = {(c.left_column, c.op, c.right_column) for c in candidates}
    assert ("amount", "<=", "fee") in pairs
    assert ("fee", "<=", "amount") in pairs


def test_same_table_pair_excludes_bare_time_column() -> None:
    """A real bug found end to end against AdventureWorks: `classify_column` lumps `time`,
    `date` and `timestamp` all under the "date" kind, but a bare `time` (time-of-day, no date
    part) has no `<=` operator against a `timestamp` column in Postgres. Pairing them crashed
    the whole rules step with `operator does not exist: time without time zone <= timestamp
    without time zone` instead of just skipping this one incomparable pair."""
    from core.connectors.base import ColumnSnapshot

    profile = _profile(
        "public.shifts",
        [_col("start_time", kind="date"), _col("modified_at", kind="date")],
        money=[],
    )
    columns = (
        ColumnSnapshot(
            name="start_time",
            data_type="time without time zone",
            nullable=True,
            has_default=False,
            is_identity=False,
            is_generated=False,
        ),
        ColumnSnapshot(
            name="modified_at",
            data_type="timestamp without time zone",
            nullable=True,
            has_default=False,
            is_identity=False,
            is_generated=False,
        ),
    )
    table = TableSnapshot(schema_name="public", name="shifts", kind="table", columns=columns)

    candidates = miners.candidates_same_table_comparison(table, profile)

    assert candidates == []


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
        '"public"."shipments"' in j and '"public"."payments"' in j and "orders" not in j
        for j in joins
    )


def test_sibling_tables_sharing_two_parents_generate_each_comparison_once() -> None:
    """Reproduces a real bug (found mining rules end to end against Pagila): the payment
    partitions each reference customer, rental AND staff, so two siblings sharing more than one
    parent had their shared money/date columns compared once per shared parent - identical
    candidates whose persisted rule subject doesn't encode which join was used, so the duplicates
    collided on knowledge_items' unique constraint ("duplicate key value violates unique
    constraint ... already exists") when kb_persist tried to write both."""
    payment_a = _table("payment_p2022_01", ("customer_id", "rental_id", "amount"))
    payment_b = _table("payment_p2022_02", ("customer_id", "rental_id", "amount"))
    customer = _table("customer", ("id",))
    rental = _table("rental", ("id",))
    rels = [
        Relationship(
            source="declared",
            child_table="public.payment_p2022_01",
            child_columns=["customer_id"],
            parent_table="public.customer",
            parent_columns=["id"],
            confidence=1.0,
        ),
        Relationship(
            source="declared",
            child_table="public.payment_p2022_02",
            child_columns=["customer_id"],
            parent_table="public.customer",
            parent_columns=["id"],
            confidence=1.0,
        ),
        Relationship(
            source="declared",
            child_table="public.payment_p2022_01",
            child_columns=["rental_id"],
            parent_table="public.rental",
            parent_columns=["id"],
            confidence=1.0,
        ),
        Relationship(
            source="declared",
            child_table="public.payment_p2022_02",
            child_columns=["rental_id"],
            parent_table="public.rental",
            parent_columns=["id"],
            confidence=1.0,
        ),
    ]
    profiles = {
        "public.payment_p2022_01": _profile(
            "public.payment_p2022_01", [_col("amount")], money=["amount"]
        ),
        "public.payment_p2022_02": _profile(
            "public.payment_p2022_02", [_col("amount")], money=["amount"]
        ),
        "public.customer": _profile("public.customer", [], money=[]),
        "public.rental": _profile("public.rental", [], money=[]),
    }
    candidates = miners.candidates_cross_table_comparison(
        [payment_a, payment_b, customer, rental], rels, profiles
    )
    keys = [(c.left_table, c.left_column, c.op, c.right_table, c.right_column) for c in candidates]
    assert len(keys) == len(set(keys))


def test_direct_relationship_and_shared_parent_generate_each_comparison_once() -> None:
    """Reproduces a real bug (found mining rules end to end against the Datapilot Store, which
    has `refunds.payment_id -> payments.id` as a direct FK, while `refunds` and `payments` ALSO
    both reference `orders` via `order_id`): the sibling-pairs loop only deduped against itself,
    not against a pair the direct-relationship loop had already covered, so the same money-column
    comparison was generated twice and collided on knowledge_items' unique constraint exactly like
    the two-shared-parents case above."""
    refunds = _table("refunds", ("payment_id", "order_id"))
    payments = _table("payments", ("id", "order_id"))
    orders = _table("orders", ("id",))
    direct = Relationship(
        source="declared",
        child_table="public.refunds",
        child_columns=["payment_id"],
        parent_table="public.payments",
        parent_columns=["id"],
        confidence=1.0,
    )
    refunds_to_orders = Relationship(
        source="declared",
        child_table="public.refunds",
        child_columns=["order_id"],
        parent_table="public.orders",
        parent_columns=["id"],
        confidence=1.0,
    )
    payments_to_orders = Relationship(
        source="declared",
        child_table="public.payments",
        child_columns=["order_id"],
        parent_table="public.orders",
        parent_columns=["id"],
        confidence=1.0,
    )
    profiles = {
        "public.refunds": _profile("public.refunds", [_col("amount")], money=["amount"]),
        "public.payments": _profile("public.payments", [_col("amount")], money=["amount"]),
        "public.orders": _profile("public.orders", [], money=[]),
    }
    candidates = miners.candidates_cross_table_comparison(
        [refunds, payments, orders],
        [direct, refunds_to_orders, payments_to_orders],
        profiles,
    )
    keys = [(c.left_table, c.left_column, c.op, c.right_table, c.right_column) for c in candidates]
    assert len(keys) == len(set(keys))
    # the direct relationship's one-hop join is still the one that's kept, not silently dropped
    assert any("JOIN" in (c.join_sql or "") for c in candidates)


def test_sibling_tables_never_pair_a_money_column_against_a_date_column() -> None:
    """Reproduces a real bug (found mining rules end to end against Pagila): a sibling table with
    both a money-like and a date-like column had its two candidate-column lists combined before
    being cross-producted, pairing a money column on one side against a date column on the other
    - the generated SQL then 500'd with "operator does not exist: numeric <= timestamp with time
    zone"."""
    payment = _table("payment", ("rental_id", "amount", "payment_date"))
    rental = _table("rental", ("rental_id", "return_date"))
    customer = _table("customer", ("id",))
    rel_payment = Relationship(
        source="declared",
        child_table="public.payment",
        child_columns=["rental_id"],
        parent_table="public.customer",
        parent_columns=["id"],
        confidence=1.0,
    )
    rel_rental = Relationship(
        source="declared",
        child_table="public.rental",
        child_columns=["rental_id"],
        parent_table="public.customer",
        parent_columns=["id"],
        confidence=1.0,
    )
    profiles = {
        "public.payment": _profile(
            "public.payment",
            [_col("amount"), _col("payment_date", "date")],
            money=["amount"],
        ),
        "public.rental": _profile("public.rental", [_col("return_date", "date")], money=[]),
        "public.customer": _profile("public.customer", [], money=[]),
    }
    candidates = miners.candidates_cross_table_comparison(
        [payment, rental, customer], [rel_payment, rel_rental], profiles
    )
    columns_used = {(c.left_column, c.right_column) for c in candidates}
    assert ("amount", "return_date") not in columns_used
    assert ("return_date", "amount") not in columns_used
