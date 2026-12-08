"""Unit tests for `core/analyzer/rules/miners.py` (SPEC-008 R7): candidate generation and
threshold evaluation against fabricated `ResultSet`s, no database needed. Also the Datapilot
Store's own decoys/constants (R7 AC7) and declared-constraint exclusion (R7 AC8)."""

from __future__ import annotations

import pytest

from core.analyzer.profiling import ColumnProfile, TableProfile, TopValue
from core.analyzer.queries import plan_table_sampling
from core.analyzer.rules import miners
from core.connectors.base import (
    ColumnMeta,
    ColumnSnapshot,
    ForeignKeySnapshot,
    PrimaryKeySnapshot,
    ResultSet,
    TableSnapshot,
)
from tests.unit.analyzer.conftest import make_settings


def _result(columns: list[str], rows: list[list[object]]) -> ResultSet:
    return ResultSet(
        columns=tuple(ColumnMeta(name=c, type="text") for c in columns),
        rows=rows,
        row_count=len(rows),
        truncated=False,
        duration_ms=1.0,
    )


def _column_profile(name: str, **kwargs: object) -> ColumnProfile:
    defaults = dict(
        kind="string", null_rate=0.0, distinct_count=1, distinct_count_approximate=False
    )
    defaults.update(kwargs)
    return ColumnProfile(name=name, **defaults)  # type: ignore[arg-type]


def _table_profile(table: str, columns: list[ColumnProfile]) -> TableProfile:
    return TableProfile(
        table=table,
        estimated_rows=1000,
        approximate=False,
        columns=columns,
        candidate_timestamp_column=None,
        candidate_status_columns=[],
        candidate_money_columns=[],
    )


# ---- allowed_values -----------------------------------------------------------------------


def test_candidates_allowed_values_skips_constant_and_free_text() -> None:
    columns = [
        _column_profile(
            "currency", distinct_count=1, top_values=[TopValue(value="USD", frequency=1000)]
        ),
        _column_profile("notes", distinct_count=5, top_values=[TopValue(value="x", frequency=200)]),
        _column_profile(
            "status",
            distinct_count=3,
            top_values=[
                TopValue(value="pending", frequency=500),
                TopValue(value="paid", frequency=400),
                TopValue(value="cancelled", frequency=100),
            ],
        ),
    ]
    profile = _table_profile("public.orders", columns)
    candidates = miners.candidates_allowed_values(_table("public.orders"), profile)
    names = {c.column for c in candidates}
    assert "currency" not in names  # constant column: never suggested
    assert "notes" not in names  # free-text name hint excluded
    assert "status" in names


def test_evaluate_allowed_values_requires_split_half_stability() -> None:
    candidate = miners.AllowedValuesCandidate(
        table="public.orders", column="status", values=["pending", "paid"], support=1000
    )
    half_a = _result(["value", "frequency"], [["pending", 300], ["paid", 200]])
    half_b_missing = _result(["value", "frequency"], [["pending", 500]])  # "paid" vanished
    assert miners.evaluate_allowed_values(candidate, half_a=half_a, half_b=half_b_missing) is None

    half_b_present = _result(["value", "frequency"], [["pending", 300], ["paid", 200]])
    rule = miners.evaluate_allowed_values(candidate, half_a=half_a, half_b=half_b_present)
    assert rule is not None
    assert rule.type == "allowed_values"
    assert rule.soft is False


def test_evaluate_allowed_values_requires_min_support() -> None:
    candidate = miners.AllowedValuesCandidate(
        table="public.orders", column="status", values=["a"], support=10
    )
    empty = _result(["value", "frequency"], [])
    assert miners.evaluate_allowed_values(candidate, half_a=empty, half_b=empty) is None


# ---- range ---------------------------------------------------------------------------------


def test_candidates_range_only_money_quantity_percentage() -> None:
    columns = [
        _column_profile("quantity", kind="numeric", min_value=1, distinct_count=5),
        _column_profile("description", kind="string", distinct_count=5),
    ]
    profile = _table_profile("public.order_items", columns)
    candidates = miners.candidates_range(profile, {"quantity": "quantity"})
    assert [c.column for c in candidates] == ["quantity"]
    assert candidates[0].min_exclusive is True  # min_value=1 > 0


def test_evaluate_range_passes_with_zero_violations() -> None:
    candidate = miners.RangeCandidate(
        table="public.order_items",
        column="quantity",
        bound=0,
        min_exclusive=True,
        also_cap_100=False,
    )
    result = _result(["violations", "support"], [[0, 500]])
    rule = miners.evaluate_range(candidate, result)
    assert rule is not None
    assert rule.soft is False
    assert rule.params == {"min": 0, "min_exclusive": True}


def test_evaluate_range_rejects_over_threshold_violations() -> None:
    candidate = miners.RangeCandidate(
        table="public.order_items",
        column="quantity",
        bound=0,
        min_exclusive=True,
        also_cap_100=False,
    )
    result = _result(["violations", "support"], [[50, 500]])  # 10% violations
    assert miners.evaluate_range(candidate, result) is None


class _FakeExecutor:
    """Minimal `QueryExecutor` (SPEC-008 R2) returning one fixed result regardless of the SQL
    text, with the built SQL/params recorded so a test can assert on them."""

    def __init__(self, result: ResultSet) -> None:
        self._result = result
        self.last_sql: str | None = None
        self.last_params: dict[str, object] | None = None

    async def run_select(
        self, sql: str, params: dict[str, object], *, max_rows: int, timeout_s: int
    ) -> ResultSet:
        self.last_sql = sql
        self.last_params = params
        return self._result


async def test_fetch_range_violations_masks_pii_like_rows() -> None:
    """R7 row-level evidence, R4 extension: a sample violating row is real customer data and must
    be masked through the same guardrail as anything else reaching the UI/a model prompt - here a
    PII-named column (`email`) riding along as the primary key."""
    from core.analyzer.queries import BoundedQueryBuilder

    candidate = miners.RangeCandidate(
        table="public.order_items",
        column="quantity",
        bound=0,
        min_exclusive=True,
        also_cap_100=False,
    )
    executor = _FakeExecutor(_result(["email", "quantity"], [["a@b.com", -1]]))
    builder = BoundedQueryBuilder(executor=executor, settings=make_settings())
    plan = plan_table_sampling("public.order_items", estimated_rows=1000, settings=make_settings())

    rows = await miners.fetch_range_violations(builder, plan, candidate, pk_columns=["email"])

    assert rows == [{"email": "x@x.xxx", "quantity": -1}]
    assert '"quantity" < 0' in executor.last_sql


async def test_fetch_range_violations_returns_empty_without_a_primary_key() -> None:
    from core.analyzer.queries import BoundedQueryBuilder

    candidate = miners.RangeCandidate(
        table="public.order_items",
        column="quantity",
        bound=0,
        min_exclusive=True,
        also_cap_100=False,
    )
    executor = _FakeExecutor(_result(["quantity"], [[-1]]))
    builder = BoundedQueryBuilder(executor=executor, settings=make_settings())
    plan = plan_table_sampling("public.order_items", estimated_rows=1000, settings=make_settings())

    rows = await miners.fetch_range_violations(builder, plan, candidate, pk_columns=[])

    assert rows == []
    assert executor.last_sql is None  # never even queried - no way to key the sample


async def test_fetch_column_comparison_violations_same_table() -> None:
    from core.analyzer.queries import BoundedQueryBuilder

    candidate = miners.ColumnComparisonCandidate(
        left_table="public.payments",
        left_column="amount",
        op="<=",
        right_table="public.payments",
        right_column="order_total",
    )
    executor = _FakeExecutor(
        _result(["payment_id", "amount", "order_total"], [[1, 150, 100]])
    )
    builder = BoundedQueryBuilder(executor=executor, settings=make_settings())
    plan = plan_table_sampling("public.payments", estimated_rows=1000, settings=make_settings())

    rows = await miners.fetch_column_comparison_violations(
        builder, plan, candidate, pk_columns=["payment_id"]
    )

    assert rows == [{"payment_id": 1, "amount": 150, "order_total": 100}]
    assert "NOT (" in executor.last_sql


async def test_fetch_column_comparison_violations_cross_table_join() -> None:
    from core.analyzer.queries import BoundedQueryBuilder

    candidate = miners.ColumnComparisonCandidate(
        left_table="public.payments",
        left_column="amount",
        op="<=",
        right_table="public.orders",
        right_column="total",
        join_sql="public.payments l JOIN public.orders r ON l.order_id = r.order_id",
    )
    executor = _FakeExecutor(
        _result(["payment_id", "public.payments.amount", "public.orders.total"], [[1, 150, 100]])
    )
    builder = BoundedQueryBuilder(executor=executor, settings=make_settings())
    plan = plan_table_sampling("public.payments", estimated_rows=1000, settings=make_settings())

    rows = await miners.fetch_column_comparison_violations(
        builder, plan, candidate, pk_columns=["payment_id"]
    )

    assert rows == [
        {"payment_id": 1, "public.payments.amount": 150, "public.orders.total": 100}
    ]
    assert "JOIN" in executor.last_sql
    assert executor.last_sql.strip().endswith("LIMIT 5")


async def test_fetch_column_comparison_violations_cross_table_same_column_name() -> None:
    """Reproduces a real bug (found testing analysis end to end): when both sides of a cross-
    table comparison use the SAME column name (e.g. `refunds.amount <= payments.amount`), aliasing
    each side to its bare column name made the second `AS "amount"` collide with and silently
    overwrite the first in the result row, dropping the left table's value entirely."""
    from core.analyzer.queries import BoundedQueryBuilder

    candidate = miners.ColumnComparisonCandidate(
        left_table="public.refunds",
        left_column="amount",
        op="<=",
        right_table="public.payments",
        right_column="amount",
        join_sql="public.refunds l JOIN public.payments r ON l.payment_id = r.id",
    )
    executor = _FakeExecutor(
        _result(["id", "public.refunds.amount", "public.payments.amount"], [[1, 5000, 1136.43]])
    )
    builder = BoundedQueryBuilder(executor=executor, settings=make_settings())
    plan = plan_table_sampling("public.refunds", estimated_rows=1000, settings=make_settings())

    rows = await miners.fetch_column_comparison_violations(
        builder, plan, candidate, pk_columns=["id"]
    )

    assert rows == [{"id": 1, "public.refunds.amount": 5000, "public.payments.amount": 1136.43}]


# ---- unique --------------------------------------------------------------------------------


def test_candidates_unique_skips_declared_primary_key() -> None:
    table = TableSnapshot(
        schema_name="public",
        name="customers",
        kind="table",
        columns=(
            ColumnSnapshot(
                name="id",
                data_type="integer",
                nullable=False,
                has_default=True,
                is_identity=True,
                is_generated=False,
            ),
            ColumnSnapshot(
                name="email",
                data_type="text",
                nullable=False,
                has_default=False,
                is_identity=False,
                is_generated=False,
            ),
        ),
        primary_key=PrimaryKeySnapshot(name="customers_pkey", columns=("id",)),
    )
    profile = _table_profile(
        "public.customers",
        [_column_profile("id", kind="numeric"), _column_profile("email", kind="string")],
    )
    candidates = miners.candidates_unique(table, profile)
    assert [c.columns for c in candidates] == [["email"]]


def test_evaluate_unique_passes_when_distinct_equals_total() -> None:
    candidate = miners.UniqueCandidate(table="public.customers", columns=["email"])
    result = _result(["total", "distinct_count"], [[500, 500]])
    rule = miners.evaluate_unique(candidate, result)
    assert rule is not None
    assert rule.params == {"columns": ["email"]}
    # Full (non-approximate) scan: existing hard-constraint behavior preserved (ADR-015).
    assert rule.evidence.approximate is False
    assert rule.soft is False
    assert rule.confidence == miners.confidence_from_evidence(rule.evidence)


def test_evaluate_unique_fails_when_duplicates_exist() -> None:
    candidate = miners.UniqueCandidate(table="public.customers", columns=["email"])
    result = _result(["total", "distinct_count"], [[500, 498]])
    assert miners.evaluate_unique(candidate, result) is None


def test_evaluate_unique_on_sampled_table_is_soft_and_flagged_approximate() -> None:
    """ADR-015: a sampled table's 'no duplicate found' is weak evidence - the rule is still
    proposed (not silently dropped) but marked soft/approximate with a reduced confidence."""
    candidate = miners.UniqueCandidate(table="public.customers", columns=["email"])
    result = _result(["total", "distinct_count"], [[500, 500]])
    full_rule = miners.evaluate_unique(candidate, result, approximate=False)
    sampled_rule = miners.evaluate_unique(candidate, result, approximate=True)
    assert full_rule is not None and sampled_rule is not None
    assert sampled_rule.evidence.approximate is True
    assert sampled_rule.soft is True
    assert sampled_rule.confidence < full_rule.confidence
    assert sampled_rule.confidence == pytest.approx(
        full_rule.confidence * miners.UNIQUE_APPROXIMATE_CONFIDENCE_PENALTY
    )


# ---- not_null ------------------------------------------------------------------------------


def test_evaluate_not_null_passes_with_zero_nulls() -> None:
    candidate = miners.NotNullCandidate(table="public.customers", column="email")
    result = _result(["violations", "support"], [[0, 500]])
    rule = miners.evaluate_not_null(candidate, result)
    assert rule is not None
    assert rule.params == {}


def test_evaluate_not_null_conditional_form() -> None:
    candidate = miners.NotNullCandidate(
        table="public.shipments",
        column="shipped_at",
        when_column="status",
        when_value="shipped",
    )
    result = _result(["violations", "support"], [[0, 300]])
    rule = miners.evaluate_not_null(candidate, result)
    assert rule is not None
    assert rule.params == {"when": {"column": "status", "in": ["shipped"]}}


def test_evaluate_not_null_fails_on_any_null() -> None:
    candidate = miners.NotNullCandidate(table="public.customers", column="phone")
    result = _result(["violations", "support"], [[1, 500]])
    assert miners.evaluate_not_null(candidate, result) is None


# ---- status_transition -----------------------------------------------------------------------


def test_evaluate_status_transition_builds_allowed_set() -> None:
    candidate = miners.StatusTransitionCandidate(
        history_table="order_status_history",
        entity_column="order_id",
        time_column="changed_at",
        from_column="from_status",
        to_column="to_status",
        target_table="orders",
        target_column="status",
    )
    result = _result(
        ["from_status", "to_status", "transition_count"],
        [
            ["pending", "paid", 4000],
            ["paid", "shipped", 3000],
            ["pending", "weird_status", 1],  # below threshold: a violation, not an allowed edge
        ],
    )
    rule = miners.evaluate_status_transition(candidate, result)
    assert rule is not None
    assert ["pending", "paid"] in rule.params["allowed"]
    assert rule.evidence.violations == 1
    assert rule.soft is True


def test_evaluate_status_transition_clean_is_not_soft() -> None:
    candidate = miners.StatusTransitionCandidate(
        history_table="order_status_history",
        entity_column="order_id",
        time_column="changed_at",
        from_column="from_status",
        to_column="to_status",
        target_table="orders",
        target_column="status",
    )
    result = _result(
        ["from_status", "to_status", "transition_count"],
        [["pending", "paid", 4000], ["paid", "shipped", 3000]],
    )
    rule = miners.evaluate_status_transition(candidate, result)
    assert rule is not None
    assert rule.soft is False
    assert rule.evidence.violations == 0


# ---- status_transition shape (b): LAG-derived -----------------------------------------------


def _fk_table(
    qualified_name: str,
    column_names: list[str],
    *,
    fk_columns: list[str] | None = None,
    referenced_table: str | None = None,
) -> TableSnapshot:
    schema, _, name = qualified_name.partition(".")
    columns = tuple(
        ColumnSnapshot(
            name=c,
            data_type="text",
            nullable=True,
            has_default=False,
            is_identity=False,
            is_generated=False,
        )
        for c in column_names
    )
    foreign_keys: tuple[ForeignKeySnapshot, ...] = ()
    if fk_columns and referenced_table:
        ref_schema, _, ref_name = referenced_table.partition(".")
        foreign_keys = (
            ForeignKeySnapshot(
                name="fk",
                columns=tuple(fk_columns),
                referenced_schema=ref_schema,
                referenced_table=ref_name,
                referenced_columns=("id",),
            ),
        )
    return TableSnapshot(
        schema_name=schema, name=name, kind="table", columns=columns, foreign_keys=foreign_keys
    )


def test_detect_status_transition_lag_candidates_finds_single_status_log_table() -> None:
    log_table = _fk_table(
        "public.order_status_log",
        ["id", "order_id", "status", "changed_at"],
        fk_columns=["order_id"],
        referenced_table="public.orders",
    )
    orders_table = _fk_table("public.orders", ["id", "status"])
    log_profile = _table_profile(
        "public.order_status_log", [_column_profile("status", distinct_count=4)]
    ).model_copy(
        update={"candidate_status_columns": ["status"], "candidate_timestamp_column": "changed_at"}
    )
    orders_profile = _table_profile(
        "public.orders", [_column_profile("status", distinct_count=4)]
    ).model_copy(update={"candidate_status_columns": ["status"]})
    profiles = {"public.order_status_log": log_profile, "public.orders": orders_profile}

    candidates = miners.detect_status_transition_lag_candidates(
        [log_table, orders_table], profiles
    )
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.history_table == "public.order_status_log"
    assert candidate.entity_column == "order_id"
    assert candidate.time_column == "changed_at"
    assert candidate.status_column == "status"
    assert candidate.target_table == "public.orders"
    assert candidate.target_column == "status"


def test_detect_status_transition_lag_candidates_skips_shape_a_tables() -> None:
    """A table with BOTH a from and a to status column is shape (a)'s job; shape (b) must not
    also fire on it with a worse, LAG-derived guess over the same data."""
    history_table = _fk_table(
        "public.order_status_history",
        ["id", "order_id", "from_status", "to_status", "changed_at"],
        fk_columns=["order_id"],
        referenced_table="public.orders",
    )
    profile = _table_profile(
        "public.order_status_history",
        [_column_profile("from_status"), _column_profile("to_status")],
    ).model_copy(
        update={
            "candidate_status_columns": ["from_status", "to_status"],
            "candidate_timestamp_column": "changed_at",
        }
    )
    orders_profile = _table_profile("public.orders", []).model_copy(
        update={"candidate_status_columns": ["status"]}
    )
    profiles = {"public.order_status_history": profile, "public.orders": orders_profile}
    candidates = miners.detect_status_transition_lag_candidates([history_table], profiles)
    assert candidates == []


def test_detect_status_transition_lag_candidates_requires_log_like_name() -> None:
    """A single-row-per-entity table (e.g. `orders` itself) with a status + timestamp column is
    not a log table - without `history`/`log`/`audit` in the name, shape (b) must not fire on it,
    since there is no reason to believe its rows are an append-only sequence per entity."""
    table = _fk_table(
        "public.orders",
        ["id", "customer_id", "status"],
        fk_columns=["customer_id"],
        referenced_table="public.customers",
    )
    profile = _table_profile("public.orders", []).model_copy(
        update={"candidate_status_columns": ["status"], "candidate_timestamp_column": "order_date"}
    )
    candidates = miners.detect_status_transition_lag_candidates([table], {"public.orders": profile})
    assert candidates == []


def test_build_status_transition_lag_query_uses_lag_window() -> None:
    settings = make_settings()
    plan = plan_table_sampling("public.order_status_log", estimated_rows=1000, settings=settings)
    candidate = miners.StatusTransitionLagCandidate(
        history_table="public.order_status_log",
        entity_column="order_id",
        time_column="changed_at",
        status_column="status",
        target_table="public.orders",
        target_column="status",
    )
    built = miners.build_status_transition_lag_query(plan, candidate)
    assert "LAG(" in built.sql
    assert "PARTITION BY" in built.sql
    assert "prev_status <> status" in built.sql


def test_evaluate_status_transition_lag_builds_allowed_set() -> None:
    candidate = miners.StatusTransitionLagCandidate(
        history_table="public.order_status_log",
        entity_column="order_id",
        time_column="changed_at",
        status_column="status",
        target_table="public.orders",
        target_column="status",
    )
    result = _result(
        ["from_status", "to_status", "transition_count"],
        [
            ["pending", "paid", 4000],
            ["paid", "shipped", 3000],
            ["pending", "weird_status", 1],  # below threshold: a violation, not an allowed edge
        ],
    )
    rule = miners.evaluate_status_transition_lag(candidate, result)
    assert rule is not None
    assert ["pending", "paid"] in rule.params["allowed"]
    assert rule.params["history"]["status_column"] == "status"
    assert "from_column" not in rule.params["history"]
    assert rule.evidence.violations == 1
    assert rule.soft is True
    assert rule.table == "public.orders"
    assert rule.columns == ["status"]


def test_evaluate_status_transition_lag_clean_is_not_soft() -> None:
    candidate = miners.StatusTransitionLagCandidate(
        history_table="public.order_status_log",
        entity_column="order_id",
        time_column="changed_at",
        status_column="status",
        target_table="public.orders",
        target_column="status",
    )
    result = _result(
        ["from_status", "to_status", "transition_count"],
        [["pending", "paid", 4000], ["paid", "shipped", 3000]],
    )
    rule = miners.evaluate_status_transition_lag(candidate, result)
    assert rule is not None
    assert rule.soft is False
    assert rule.evidence.violations == 0


def test_evaluate_status_transition_lag_requires_min_support() -> None:
    candidate = miners.StatusTransitionLagCandidate(
        history_table="public.order_status_log",
        entity_column="order_id",
        time_column="changed_at",
        status_column="status",
        target_table="public.orders",
        target_column="status",
    )
    result = _result(["from_status", "to_status", "transition_count"], [["pending", "paid", 5]])
    assert miners.evaluate_status_transition_lag(candidate, result) is None


# ---- column_comparison -----------------------------------------------------------------------


def test_evaluate_column_comparison_zero_violations_is_hard() -> None:
    candidate = miners.ColumnComparisonCandidate(
        left_table="public.shipments",
        left_column="shipped_at",
        op=">=",
        right_table="public.payments",
        right_column="paid_at",
    )
    result = _result(["violations", "support"], [[0, 1000]])
    rule = miners.evaluate_column_comparison(candidate, result)
    assert rule is not None
    assert rule.soft is False


def test_evaluate_column_comparison_with_violations_is_soft() -> None:
    """The Datapilot Store's rule 5: payments.amount vs order total, 12 known mismatches, must be
    soft with its violation evidence, never a hard rule (ground truth, R13 gate)."""
    candidate = miners.ColumnComparisonCandidate(
        left_table="public.payments",
        left_column="amount",
        op="==",
        right_table="public.orders",
        right_column="order_total",
    )
    result = _result(["violations", "support"], [[12, 5000]])
    rule = miners.evaluate_column_comparison(candidate, result)
    assert rule is not None
    assert rule.soft is True
    assert rule.evidence.violations == 12


def test_evaluate_column_comparison_too_many_violations_not_suggested() -> None:
    candidate = miners.ColumnComparisonCandidate(
        left_table="public.payments",
        left_column="amount",
        op="==",
        right_table="public.orders",
        right_column="order_total",
    )
    result = _result(["violations", "support"], [[100, 1000]])  # 10% violations
    assert miners.evaluate_column_comparison(candidate, result) is None


def test_build_column_comparison_query_same_table_no_join() -> None:
    settings = make_settings()
    plan = plan_table_sampling("public.shipments", estimated_rows=100, settings=settings)
    candidate = miners.ColumnComparisonCandidate(
        left_table="public.shipments",
        left_column="shipped_at",
        op=">=",
        right_table="public.shipments",
        right_column="created_at",
    )
    built = miners.build_column_comparison_query(plan, candidate)
    assert "JOIN" not in built.sql
    assert "shipped_at" in built.sql and "created_at" in built.sql


def _table(qualified_name: str) -> TableSnapshot:
    schema, _, name = qualified_name.partition(".")
    return TableSnapshot(schema_name=schema, name=name, kind="table", columns=())
