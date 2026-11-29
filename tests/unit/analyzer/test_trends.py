"""Unit tests for `core/analyzer/trends.py` (SPEC-008 R8): query shape, series parsing and growth
computation, no database needed."""

from __future__ import annotations

from core.analyzer import trends
from core.analyzer.queries import plan_table_sampling
from core.connectors.base import ColumnMeta, ResultSet
from tests.unit.analyzer.conftest import make_settings


def _result(columns: list[str], rows: list[list[object]]) -> ResultSet:
    return ResultSet(
        columns=tuple(ColumnMeta(name=c, type="text") for c in columns),
        rows=rows,
        row_count=len(rows),
        truncated=False,
        duration_ms=1.0,
    )


def test_build_monthly_counts_query_excludes_current_month() -> None:
    settings = make_settings()
    plan = plan_table_sampling("public.orders", estimated_rows=100, settings=settings)
    built = trends.build_monthly_counts_query(plan, "created_at")
    assert "date_trunc('month'" in built.sql
    assert "< date_trunc('month', now())" in built.sql


def test_parse_series() -> None:
    result = _result(["period", "value"], [["2024-01-01", 10], ["2024-02-01", 15]])
    series = trends.parse_series(result)
    assert [p.value for p in series] == [10.0, 15.0]


def test_parse_money_series() -> None:
    result = _result(["period", "total", "mean"], [["2024-01-01", 1000.0, 50.0]])
    sums, avgs = trends.parse_money_series(result)
    assert sums[0].value == 1000.0
    assert avgs[0].value == 50.0


def test_parse_top_value_shares() -> None:
    result = _result(["value", "frequency"], [["pending", 60], ["paid", 40]])
    shares = trends.parse_top_value_shares(result)
    assert shares[0].value == "pending"
    assert shares[0].share == 0.6
    assert shares[1].share == 0.4


def test_growth_pct_computes_percentage_change() -> None:
    series = [
        trends.SeriesPoint(period="2024-01-01", value=100),
        trends.SeriesPoint(period="2024-02-01", value=120),
    ]
    assert trends.growth_pct(series) == 20.0


def test_growth_pct_none_with_fewer_than_two_points() -> None:
    assert trends.growth_pct([trends.SeriesPoint(period="2024-01-01", value=100)]) is None


def test_growth_pct_none_when_previous_is_zero() -> None:
    series = [
        trends.SeriesPoint(period="2024-01-01", value=0),
        trends.SeriesPoint(period="2024-02-01", value=50),
    ]
    assert trends.growth_pct(series) is None
