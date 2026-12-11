"""Unit tests for `core/analyzer/profiling.py` (SPEC-008 R3): pure query shape and result parsing,
no database needed."""

from __future__ import annotations

from datetime import UTC, datetime

from core.analyzer import profiling
from core.analyzer.queries import plan_table_sampling
from core.connectors.base import ColumnMeta, ColumnSnapshot, ResultSet
from tests.unit.analyzer.conftest import make_settings as _settings


def _column(name: str, data_type: str, nullable: bool = True) -> ColumnSnapshot:
    return ColumnSnapshot(
        name=name,
        data_type=data_type,
        nullable=nullable,
        has_default=False,
        is_identity=False,
        is_generated=False,
    )


def _result(columns: list[str], rows: list[list[object]]) -> ResultSet:
    return ResultSet(
        columns=tuple(ColumnMeta(name=c, type="text") for c in columns),
        rows=rows,
        row_count=len(rows),
        truncated=False,
        duration_ms=1.0,
    )


def test_classify_column() -> None:
    assert profiling.classify_column("integer") == "numeric"
    assert profiling.classify_column("numeric(10,2)") == "numeric"
    assert profiling.classify_column("timestamp with time zone") == "date"
    assert profiling.classify_column("character varying") == "string"
    assert profiling.classify_column("boolean") == "boolean"
    assert profiling.classify_column("bytea") == "other"


def test_classify_column_treats_any_array_type_as_other() -> None:
    """Reproduces a real bug (found profiling a Pagila `text[]` "special_features" column): every
    hint below substring-matches an array type's reported name (`text[]`, `integer[]`,
    `character varying[]`), misclassifying it as that scalar kind - `string`'s LENGTH() calls then
    500'd with "function length(text[]) does not exist"."""
    assert profiling.classify_column("text[]") == "other"


def test_classify_column_treats_point_as_other_not_numeric() -> None:
    """Reproduces a real bug (found profiling airlines's `coordinates` column): `"int" in
    "point"` is true (`po-int`), so plain substring matching against `_NUMERIC_HINTS`
    misclassified `point` as `numeric` - `build_stats_query` then asked for `min(point)`/
    `avg(point)`, neither of which Postgres defines for a geometric type."""
    assert profiling.classify_column("point") == "other"


def test_classify_column_treats_interval_as_other_not_numeric() -> None:
    """Reproduces a real bug (found profiling airlines's `scheduled_duration` column): `"int" in
    "interval"` is also true - `AVG(CAST("scheduled_duration" AS numeric))` 500'd with "cannot
    cast type interval to numeric"."""
    assert profiling.classify_column("interval") == "other"
    assert profiling.classify_column("integer[]") == "other"
    assert profiling.classify_column("character varying[]") == "other"
    assert profiling.classify_column("boolean[]") == "other"


def test_build_stats_query_includes_numeric_aggregates() -> None:
    settings = _settings()
    plan = plan_table_sampling("public.orders", estimated_rows=100, settings=settings)
    column = _column("amount", "numeric")
    built = profiling.build_stats_query(plan, column, "numeric")
    assert "percentile_cont(0.5)" in built.sql
    assert "stddev(" in built.sql
    assert '"amount"' in built.sql


def test_build_stats_query_includes_string_lengths() -> None:
    settings = _settings()
    plan = plan_table_sampling("public.orders", estimated_rows=100, settings=settings)
    column = _column("notes", "text")
    built = profiling.build_stats_query(plan, column, "string")
    assert "min(length(" in built.sql
    assert "avg(length(" in built.sql


def test_build_stats_query_omits_min_max_for_other_kind() -> None:
    """Reproduces a real bug (found profiling a Northwind-shaped `bytea` "picture" column):
    Postgres has no MIN/MAX aggregate for most types `classify_column` can't place ("other"),
    so asking for it 500'd with "function min(bytea) does not exist" instead of just skipping it.
    """
    settings = _settings()
    plan = plan_table_sampling("public.employees", estimated_rows=100, settings=settings)
    column = _column("picture", "bytea")
    built = profiling.build_stats_query(plan, column, "other")
    assert "min(" not in built.sql.lower()
    assert "max(" not in built.sql.lower()
    assert "distinct_count" in built.sql


def test_build_stats_query_omits_min_max_for_boolean_kind() -> None:
    """Reproduces a real bug (found profiling a Pagila `boolean` "activebool" column): Postgres
    has no built-in MIN/MAX aggregate for boolean either, so this 500'd the same way as the
    `bytea` case above with "function min(boolean) does not exist"."""
    settings = _settings()
    plan = plan_table_sampling("public.customer", estimated_rows=100, settings=settings)
    column = _column("activebool", "boolean")
    built = profiling.build_stats_query(plan, column, "boolean")
    assert "min(" not in built.sql.lower()
    assert "max(" not in built.sql.lower()


def test_parse_column_profile_computes_null_rate() -> None:
    column = _column("status", "text")
    stats = _result(
        ["null_count", "total_count", "distinct_count", "min_value", "max_value"],
        [[2, 10, 3, "a", "c"]],
    )
    top_values = _result(["value", "frequency"], [["a", 5], ["b", 3]])
    samples = _result(["value"], [["a"], ["b"]])
    profile = profiling.parse_column_profile(
        column, "string", stats=stats, top_values=top_values, samples=samples, approximate=False
    )
    assert profile.null_rate == 0.2
    assert profile.distinct_count == 3
    assert profile.top_values[0].value == "a"
    assert profile.top_values[0].frequency == 5
    assert profile.sample_values == ["a", "b"]


def test_parse_column_profile_truncates_long_samples() -> None:
    column = _column("notes", "text")
    stats = _result(["null_count", "total_count", "distinct_count"], [[0, 1, 1]])
    top_values = _result(["value", "frequency"], [])
    long_value = "x" * 100
    samples = _result(["value"], [[long_value]])
    profile = profiling.parse_column_profile(
        column, "string", stats=stats, top_values=top_values, samples=samples, approximate=False
    )
    assert len(profile.sample_values[0]) == profiling.SAMPLE_VALUE_TRUNCATE_CHARS


def test_candidate_timestamp_column_prefers_created_at() -> None:
    columns = [_column("created_at", "timestamp"), _column("updated_at", "timestamp")]
    profiles = {
        "created_at": profiling.ColumnProfile(
            name="created_at",
            kind="date",
            null_rate=0.0,
            distinct_count=10,
            distinct_count_approximate=False,
            min_value=datetime(2020, 1, 1, tzinfo=UTC),
            max_value=datetime(2021, 1, 1, tzinfo=UTC),
        ),
        "updated_at": profiling.ColumnProfile(
            name="updated_at",
            kind="date",
            null_rate=0.0,
            distinct_count=10,
            distinct_count_approximate=False,
            min_value=datetime(2020, 1, 1, tzinfo=UTC),
            max_value=datetime(2024, 1, 1, tzinfo=UTC),
        ),
    }
    assert profiling.candidate_timestamp_column(columns, profiles) == "created_at"


def test_candidate_timestamp_column_falls_back_to_widest_range() -> None:
    columns = [_column("shipped_on", "date"), _column("delivered_on", "date")]
    profiles = {
        "shipped_on": profiling.ColumnProfile(
            name="shipped_on",
            kind="date",
            null_rate=0.0,
            distinct_count=10,
            distinct_count_approximate=False,
            min_value=datetime(2020, 1, 1, tzinfo=UTC),
            max_value=datetime(2020, 2, 1, tzinfo=UTC),
        ),
        "delivered_on": profiling.ColumnProfile(
            name="delivered_on",
            kind="date",
            null_rate=0.0,
            distinct_count=10,
            distinct_count_approximate=False,
            min_value=datetime(2018, 1, 1, tzinfo=UTC),
            max_value=datetime(2023, 1, 1, tzinfo=UTC),
        ),
    }
    assert profiling.candidate_timestamp_column(columns, profiles) == "delivered_on"


def test_estimate_distinct_from_pg_stats_handles_positive_and_negative() -> None:
    # Positive n_distinct is reported as an absolute count already.
    assert profiling.estimate_distinct_from_pg_stats(18_000.0, 20_000) == 18_000
    # Negative n_distinct is -(distinct/total); -0.9 over 20,000 rows -> 18,000.
    assert profiling.estimate_distinct_from_pg_stats(-0.9, 20_000) == 18_000


def test_pg_stats_is_fresh_requires_a_recent_analyze() -> None:
    now = datetime(2026, 1, 8, tzinfo=UTC)
    recent = datetime(2026, 1, 2, tzinfo=UTC)  # 6 days ago
    stale = datetime(2025, 1, 1, tzinfo=UTC)
    assert profiling.pg_stats_is_fresh(recent, None, now=now) is True
    assert profiling.pg_stats_is_fresh(None, recent, now=now) is True
    assert profiling.pg_stats_is_fresh(stale, None, now=now) is False
    assert profiling.pg_stats_is_fresh(None, None, now=now) is False  # never analyzed


def test_build_pg_stats_distinct_query_shape() -> None:
    built = profiling.build_pg_stats_distinct_query("public", "customer", "email")
    assert "pg_catalog.pg_stats" in built.sql
    assert built.params == {"schema": "public", "table": "customer", "column": "email"}


def test_build_pg_stats_freshness_query_shape() -> None:
    built = profiling.build_pg_stats_freshness_query("public", "customer")
    assert "pg_catalog.pg_stat_user_tables" in built.sql
    assert built.params == {"schema": "public", "table": "customer"}


def test_parse_column_profile_prefers_fresh_pg_stats_over_sampled_raw() -> None:
    column = _column("high_card_val", "text")
    # The sampled (unscaled) count is grossly wrong (ADR-016's measured 89.3% error case);
    # pg_stats landed on the true value.
    stats = _result(["null_count", "total_count", "distinct_count"], [[0, 2000, 1926]])
    top_values = _result(["value", "frequency"], [])
    samples = _result(["value"], [])
    profile = profiling.parse_column_profile(
        column,
        "string",
        stats=stats,
        top_values=top_values,
        samples=samples,
        approximate=True,
        estimated_rows=20_000,
        pg_stats_n_distinct=18_000.0,
        pg_stats_fresh=True,
    )
    assert profile.distinct_count == 18_000
    assert profile.distinct_count_source == "pg_stats"
    assert profile.distinct_count_approximate is True


def test_parse_column_profile_falls_back_to_sampled_raw_when_pg_stats_not_fresh() -> None:
    column = _column("high_card_val", "text")
    stats = _result(["null_count", "total_count", "distinct_count"], [[0, 2000, 1926]])
    top_values = _result(["value", "frequency"], [])
    samples = _result(["value"], [])
    profile = profiling.parse_column_profile(
        column,
        "string",
        stats=stats,
        top_values=top_values,
        samples=samples,
        approximate=True,
        estimated_rows=20_000,
        pg_stats_n_distinct=18_000.0,
        pg_stats_fresh=False,
    )
    assert profile.distinct_count == 1_926
    assert profile.distinct_count_source == "sampled_raw"


def test_parse_column_profile_falls_back_to_sampled_raw_when_pg_stats_has_no_row() -> None:
    column = _column("high_card_val", "text")
    stats = _result(["null_count", "total_count", "distinct_count"], [[0, 2000, 1926]])
    top_values = _result(["value", "frequency"], [])
    samples = _result(["value"], [])
    profile = profiling.parse_column_profile(
        column,
        "string",
        stats=stats,
        top_values=top_values,
        samples=samples,
        approximate=True,
        estimated_rows=20_000,
        pg_stats_n_distinct=None,
        pg_stats_fresh=True,
    )
    assert profile.distinct_count == 1_926
    assert profile.distinct_count_source == "sampled_raw"


def test_parse_column_profile_exact_scan_source_when_not_approximate() -> None:
    column = _column("status", "text")
    stats = _result(["null_count", "total_count", "distinct_count"], [[0, 10, 3]])
    top_values = _result(["value", "frequency"], [])
    samples = _result(["value"], [])
    profile = profiling.parse_column_profile(
        column, "string", stats=stats, top_values=top_values, samples=samples, approximate=False
    )
    assert profile.distinct_count_source == "exact_scan"


def test_candidate_status_and_money_columns() -> None:
    columns = [
        _column("status", "text"),
        _column("amount", "numeric"),
        _column("notes", "text"),
    ]
    profiles = {
        "status": profiling.ColumnProfile(
            name="status",
            kind="string",
            null_rate=0.0,
            distinct_count=5,
            distinct_count_approximate=False,
        ),
        "amount": profiling.ColumnProfile(
            name="amount",
            kind="numeric",
            null_rate=0.0,
            distinct_count=100,
            distinct_count_approximate=False,
        ),
        "notes": profiling.ColumnProfile(
            name="notes",
            kind="string",
            null_rate=0.0,
            distinct_count=500,
            distinct_count_approximate=False,
        ),
    }
    assert profiling.candidate_status_columns(columns, profiles) == ["status"]
    assert profiling.candidate_money_columns(columns, profiles) == ["amount"]
