"""Unit test for `detect_status_transition_candidates` (SPEC-008 R7, shape (a)): detects the
Datapilot Store's `order_status_history` shape (history table with from/to columns, a time column,
a single-column FK to the entity table whose profile names a status-like column)."""

from __future__ import annotations

from core.analyzer.profiling import ColumnProfile, TableProfile
from core.analyzer.rules import miners
from core.connectors.base import ColumnSnapshot, ForeignKeySnapshot, TableSnapshot


def _col(name: str, data_type: str = "text") -> ColumnSnapshot:
    return ColumnSnapshot(
        name=name,
        data_type=data_type,
        nullable=True,
        has_default=False,
        is_identity=False,
        is_generated=False,
    )


def test_detects_dedicated_history_table() -> None:
    history = TableSnapshot(
        schema_name="public",
        name="order_status_history",
        kind="table",
        columns=(
            _col("order_id", "integer"),
            _col("from_status"),
            _col("to_status"),
            _col("changed_at", "timestamp"),
        ),
        foreign_keys=(
            ForeignKeySnapshot(
                name="fk_order",
                columns=("order_id",),
                referenced_schema="public",
                referenced_table="orders",
                referenced_columns=("id",),
            ),
        ),
    )
    orders = TableSnapshot(
        schema_name="public", name="orders", kind="table", columns=(_col("status"),)
    )

    history_profile = TableProfile(
        table="public.order_status_history",
        estimated_rows=1000,
        approximate=False,
        columns=[
            ColumnProfile(
                name="changed_at",
                kind="date",
                null_rate=0.0,
                distinct_count=900,
                distinct_count_approximate=False,
            )
        ],
        candidate_timestamp_column="changed_at",
        candidate_status_columns=[],
        candidate_money_columns=[],
    )
    orders_profile = TableProfile(
        table="public.orders",
        estimated_rows=500,
        approximate=False,
        columns=[],
        candidate_timestamp_column=None,
        candidate_status_columns=["status"],
        candidate_money_columns=[],
    )
    candidates = miners.detect_status_transition_candidates(
        [history, orders],
        {"public.order_status_history": history_profile, "public.orders": orders_profile},
    )
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.history_table == "public.order_status_history"
    assert candidate.entity_column == "order_id"
    assert candidate.target_table == "public.orders"
    assert candidate.target_column == "status"


def test_no_match_without_from_to_columns() -> None:
    plain = TableSnapshot(
        schema_name="public", name="order_history", kind="table", columns=(_col("status"),)
    )
    assert miners.detect_status_transition_candidates([plain], {}) == []
