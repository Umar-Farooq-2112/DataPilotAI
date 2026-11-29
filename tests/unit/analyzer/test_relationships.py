"""Unit tests for `core/analyzer/relationships.py` (SPEC-008 R6): declared FKs, naming-pattern
candidate generation, and overlap/uniqueness threshold evaluation, no database needed."""

from __future__ import annotations

from core.analyzer import relationships as rel
from core.connectors.base import (
    ColumnMeta,
    ColumnSnapshot,
    ForeignKeySnapshot,
    PrimaryKeySnapshot,
    ResultSet,
    TableSnapshot,
)


def _result(columns: list[str], rows: list[list[object]]) -> ResultSet:
    return ResultSet(
        columns=tuple(ColumnMeta(name=c, type="text") for c in columns),
        rows=rows,
        row_count=len(rows),
        truncated=False,
        duration_ms=1.0,
    )


def _col(name: str, data_type: str = "integer") -> ColumnSnapshot:
    return ColumnSnapshot(
        name=name,
        data_type=data_type,
        nullable=True,
        has_default=False,
        is_identity=False,
        is_generated=False,
    )


def test_declared_relationships_confidence_one() -> None:
    orders = TableSnapshot(
        schema_name="public",
        name="orders",
        kind="table",
        columns=(_col("id"), _col("customer_id")),
        foreign_keys=(
            ForeignKeySnapshot(
                name="fk_customer",
                columns=("customer_id",),
                referenced_schema="public",
                referenced_table="customers",
                referenced_columns=("id",),
            ),
        ),
    )
    results = rel.declared_relationships([orders])
    assert len(results) == 1
    assert results[0].confidence == 1.0
    assert results[0].source == "declared"


def test_candidates_inferred_matches_table_id_pattern() -> None:
    customers = TableSnapshot(
        schema_name="public",
        name="customers",
        kind="table",
        columns=(_col("id"),),
        primary_key=PrimaryKeySnapshot(name="customers_pkey", columns=("id",)),
    )
    orders = TableSnapshot(
        schema_name="public",
        name="orders",
        kind="table",
        columns=(_col("id"), _col("customer_id")),
        primary_key=PrimaryKeySnapshot(name="orders_pkey", columns=("id",)),
    )
    candidates = rel.candidates_inferred([customers, orders], declared=[])
    matches = [c for c in candidates if c.child_column == "customer_id"]
    assert len(matches) == 1
    assert matches[0].parent_table == "public.customers"
    assert matches[0].parent_column == "id"


def test_candidates_inferred_excludes_incompatible_types() -> None:
    customers = TableSnapshot(
        schema_name="public",
        name="customers",
        kind="table",
        columns=(_col("id", "uuid"),),
        primary_key=PrimaryKeySnapshot(name="customers_pkey", columns=("id",)),
    )
    orders = TableSnapshot(
        schema_name="public",
        name="orders",
        kind="table",
        columns=(_col("customer_id", "integer"),),
    )
    candidates = rel.candidates_inferred([customers, orders], declared=[])
    assert candidates == []


def test_evaluate_inferred_requires_high_overlap_and_unique_parent() -> None:
    candidate = rel.InferredCandidate(
        child_table="public.orders",
        child_column="customer_id",
        parent_table="public.customers",
        parent_column="id",
    )
    overlap_result = _result(["matched", "support"], [[995, 1000]])
    parent_unique = _result(["distinct_count", "total"], [[500, 500]])
    relationship = rel.evaluate_inferred(
        candidate,
        overlap_result=overlap_result,
        parent_unique_result=parent_unique,
        approximate=False,
        query_hash="abc",
    )
    assert relationship is not None
    assert relationship.confidence == 0.995 * (1000 / 1000)


def test_evaluate_inferred_rejects_low_overlap() -> None:
    candidate = rel.InferredCandidate(
        child_table="public.orders",
        child_column="customer_id",
        parent_table="public.customers",
        parent_column="id",
    )
    overlap_result = _result(["matched", "support"], [[500, 1000]])
    parent_unique = _result(["distinct_count", "total"], [[500, 500]])
    assert (
        rel.evaluate_inferred(
            candidate,
            overlap_result=overlap_result,
            parent_unique_result=parent_unique,
            approximate=False,
            query_hash="abc",
        )
        is None
    )


def test_evaluate_inferred_rejects_non_unique_parent() -> None:
    candidate = rel.InferredCandidate(
        child_table="public.orders",
        child_column="customer_id",
        parent_table="public.customers",
        parent_column="id",
    )
    overlap_result = _result(["matched", "support"], [[995, 1000]])
    parent_unique = _result(["distinct_count", "total"], [[400, 500]])  # not unique
    assert (
        rel.evaluate_inferred(
            candidate,
            overlap_result=overlap_result,
            parent_unique_result=parent_unique,
            approximate=False,
            query_hash="abc",
        )
        is None
    )


def test_build_overlap_query_aliases_child_table() -> None:
    from core.analyzer.queries import plan_table_sampling
    from tests.unit.analyzer.conftest import make_settings

    settings = make_settings()
    plan = plan_table_sampling("public.orders", estimated_rows=100, settings=settings)
    candidate = rel.InferredCandidate(
        child_table="public.orders",
        child_column="customer_id",
        parent_table="public.customers",
        parent_column="id",
    )
    built = rel.build_overlap_query(plan, candidate)
    assert "EXISTS" in built.sql
    assert "public.orders c" in built.sql
