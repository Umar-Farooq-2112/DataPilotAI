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


def test_candidates_inferred_excludes_views() -> None:
    """SPEC-021 R1/AC1: a view must never be treated as a FK-bearing child or parent - the
    Pagila baseline found `actor_info` (a view) wrongly proposed as a child of `actor`."""
    actor = TableSnapshot(
        schema_name="public",
        name="actor",
        kind="table",
        columns=(_col("actor_id"),),
        primary_key=PrimaryKeySnapshot(name="actor_pkey", columns=("actor_id",)),
    )
    actor_info = TableSnapshot(
        schema_name="public",
        name="actor_info",
        kind="view",
        columns=(_col("actor_id"),),
    )
    candidates = rel.candidates_inferred([actor, actor_info], declared=[])
    assert candidates == []


def test_candidates_inferred_excludes_materialized_views_as_parent() -> None:
    mv = TableSnapshot(
        schema_name="public",
        name="customers",
        kind="materialized_view",
        columns=(_col("id"),),
        primary_key=PrimaryKeySnapshot(name="customers_pkey", columns=("id",)),
    )
    orders = TableSnapshot(
        schema_name="public",
        name="orders",
        kind="table",
        columns=(_col("customer_id"),),
    )
    candidates = rel.candidates_inferred([mv, orders], declared=[])
    assert candidates == []


def test_candidates_inferred_matches_suffix_pattern() -> None:
    """SPEC-021 R2/AC2: `original_language_id` must match `language_id`'s pattern via suffix,
    not only via exact equality - the Pagila baseline missed this false negative."""
    language = TableSnapshot(
        schema_name="public",
        name="language",
        kind="table",
        columns=(_col("language_id"),),
        primary_key=PrimaryKeySnapshot(name="language_pkey", columns=("language_id",)),
    )
    film = TableSnapshot(
        schema_name="public",
        name="film",
        kind="table",
        columns=(_col("original_language_id"),),
    )
    candidates = rel.candidates_inferred([language, film], declared=[])
    matches = [c for c in candidates if c.child_column == "original_language_id"]
    assert len(matches) == 1
    assert matches[0].parent_table == "public.language"


def test_candidates_inferred_rejects_ambiguous_suffix_match() -> None:
    """A suffix match against more than one parent table in the same schema is skipped, not
    guessed (SPEC-021 R2). `x_sub_unit_id` is a genuine suffix of both `unit`'s pattern
    (`unit_id`, matched as `..._unit_id`) and `sub_unit`'s pattern (`sub_unit_id`, matched as
    `..._sub_unit_id`) - a real ambiguous case, not a contrived one."""
    unit = TableSnapshot(
        schema_name="public",
        name="unit",
        kind="table",
        columns=(_col("id"),),
        primary_key=PrimaryKeySnapshot(name="unit_pkey", columns=("id",)),
    )
    sub_unit = TableSnapshot(
        schema_name="public",
        name="sub_unit",
        kind="table",
        columns=(_col("id"),),
        primary_key=PrimaryKeySnapshot(name="sub_unit_pkey", columns=("id",)),
    )
    child = TableSnapshot(
        schema_name="public",
        name="widgets",
        kind="table",
        columns=(_col("x_sub_unit_id"),),
    )
    candidates = rel.candidates_inferred([unit, sub_unit, child], declared=[])
    matches = [c for c in candidates if c.child_column == "x_sub_unit_id"]
    assert matches == []


def test_evaluate_inferred_allows_below_floor_support_at_perfect_overlap() -> None:
    """SPEC-021 R3/AC3: a table smaller than MIN_CHILD_SUPPORT (e.g. `staff`, a handful of rows)
    must still be evaluated when its overlap is exactly 1.0, not auto-rejected by the floor."""
    candidate = rel.InferredCandidate(
        child_table="public.staff",
        child_column="address_id",
        parent_table="public.address",
        parent_column="address_id",
    )
    overlap_result = _result(["matched", "support"], [[2, 2]])  # support << MIN_CHILD_SUPPORT
    parent_unique = _result(["distinct_count", "total"], [[603, 603]])
    relationship = rel.evaluate_inferred(
        candidate,
        overlap_result=overlap_result,
        parent_unique_result=parent_unique,
        approximate=False,
        query_hash="abc",
    )
    assert relationship is not None


def test_evaluate_inferred_still_rejects_below_floor_support_with_imperfect_overlap() -> None:
    """The floor still protects genuinely low-signal small-table cases: below-floor support with
    overlap < 1.0 remains rejected exactly as before (SPEC-021 R3)."""
    candidate = rel.InferredCandidate(
        child_table="public.staff",
        child_column="address_id",
        parent_table="public.address",
        parent_column="address_id",
    )
    overlap_result = _result(["matched", "support"], [[1, 2]])  # 50% overlap, tiny sample
    parent_unique = _result(["distinct_count", "total"], [[603, 603]])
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


def test_evaluate_inferred_coincidental_surrogate_overlap_still_rejected() -> None:
    """SPEC-021 AC4 regression: the loosened floor (R3) must not reopen the coincidental-overlap
    problem - two unrelated surrogate-id columns, one a numeric subset of the other with no name
    correspondence, must still be rejected at the candidate-generation stage (no name match), so
    this never even reaches `evaluate_inferred`."""
    widgets = TableSnapshot(
        schema_name="public",
        name="widgets",
        kind="table",
        columns=(_col("id"),),
        primary_key=PrimaryKeySnapshot(name="widgets_pkey", columns=("id",)),
    )
    gadgets = TableSnapshot(
        schema_name="public",
        name="gadgets",
        kind="table",
        columns=(_col("id"),),
        primary_key=PrimaryKeySnapshot(name="gadgets_pkey", columns=("id",)),
    )
    candidates = rel.candidates_inferred([widgets, gadgets], declared=[])
    assert candidates == []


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
