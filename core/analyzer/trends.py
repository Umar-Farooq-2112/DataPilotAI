"""`kb_trends` (SPEC-008 R8): counts over time, top-value shares and period-over-period growth for
tables with a candidate timestamp column. No model calls; query building, series parsing and growth
computation are pure (unit-tested without a database)."""

from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, ConfigDict

from core.analyzer.queries import BoundedQueryBuilder, BuiltQuery, TableSamplingPlan, select_from
from core.connectors.base import ResultSet

MIN_TABLE_ROWS = 100
MONTHLY_WINDOW_MONTHS = 24
DAILY_WINDOW_DAYS = 60
MAX_TOP_VALUES = 10
MAX_CATEGORICAL_DISTINCT = 50


class SeriesPoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    period: str  # ISO date string (month or day start)
    value: float


class TopValueShare(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: Any
    share: float


class TrendResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    table: str
    timestamp_column: str
    approximate: bool
    monthly_counts: list[SeriesPoint]
    daily_counts: list[SeriesPoint]
    monthly_money_sum: list[SeriesPoint] = []
    monthly_money_avg: list[SeriesPoint] = []
    top_values: dict[str, list[TopValueShare]] = {}
    growth_month_over_month_pct: float | None = None
    growth_week_over_week_pct: float | None = None


# ---- query building (pure) ----------------------------------------------------------------------


def build_monthly_counts_query(plan: TableSamplingPlan, timestamp_column: str) -> BuiltQuery:
    quoted = f'"{timestamp_column}"'
    return select_from(
        plan,
        f"date_trunc('month', {quoted}) AS period, count(*) AS value",
        where=(
            f"{quoted} >= date_trunc('month', now()) - interval '{MONTHLY_WINDOW_MONTHS} months' "
            f"AND {quoted} < date_trunc('month', now())"
        ),
        group_by="period",
        order_by="period",
        limit=MONTHLY_WINDOW_MONTHS,
    )


def build_daily_counts_query(plan: TableSamplingPlan, timestamp_column: str) -> BuiltQuery:
    quoted = f'"{timestamp_column}"'
    return select_from(
        plan,
        f"date_trunc('day', {quoted}) AS period, count(*) AS value",
        where=(
            f"{quoted} >= date_trunc('day', now()) - interval '{DAILY_WINDOW_DAYS} days' "
            f"AND {quoted} < date_trunc('day', now())"
        ),
        group_by="period",
        order_by="period",
        limit=DAILY_WINDOW_DAYS,
    )


def build_monthly_money_query(
    plan: TableSamplingPlan, timestamp_column: str, money_column: str
) -> BuiltQuery:
    ts_quoted = f'"{timestamp_column}"'
    money_quoted = f'"{money_column}"'
    return select_from(
        plan,
        f"date_trunc('month', {ts_quoted}) AS period, sum({money_quoted}) AS total, "
        f"avg({money_quoted}) AS mean",
        where=(
            f"{ts_quoted} >= date_trunc('month', now()) - interval "
            f"'{MONTHLY_WINDOW_MONTHS} months' AND {ts_quoted} < date_trunc('month', now())"
        ),
        group_by="period",
        order_by="period",
        limit=MONTHLY_WINDOW_MONTHS,
    )


def build_top_values_share_query(plan: TableSamplingPlan, column: str) -> BuiltQuery:
    quoted = f'"{column}"'
    return select_from(
        plan,
        f"{quoted} AS value, count(*) AS frequency",
        where=f"{quoted} IS NOT NULL",
        group_by=quoted,
        order_by="frequency DESC",
        limit=MAX_TOP_VALUES,
    )


def build_weekly_counts_query(plan: TableSamplingPlan, timestamp_column: str) -> BuiltQuery:
    quoted = f'"{timestamp_column}"'
    return select_from(
        plan,
        f"date_trunc('week', {quoted}) AS period, count(*) AS value",
        where=(
            f"{quoted} >= date_trunc('week', now()) - interval '4 weeks' "
            f"AND {quoted} < date_trunc('week', now())"
        ),
        group_by="period",
        order_by="period",
        limit=4,
    )


# ---- parsing and growth (pure) ------------------------------------------------------------------


def parse_series(result: ResultSet) -> list[SeriesPoint]:
    names = [c.name for c in result.columns]
    points = []
    for row in result.rows:
        row_dict = dict(zip(names, row, strict=True))
        points.append(SeriesPoint(period=str(row_dict["period"]), value=float(row_dict["value"])))
    return points


def _finite_or_zero(value: Any) -> float:
    """`SUM`/`AVG` over a `double precision` column that itself stores `Infinity`/`NaN` returns
    that same non-finite value - psycopg's `Jsonb` writer then emits the non-standard JSON
    literal `Infinity`, which `steps.output`'s strict `jsonb` column rejects
    (`InvalidTextRepresentation`), crashing the worker outside this step's own error handling
    (the same class of bug `core/analyzer/profiling.py`'s `_finite_or_none` fixed for `mean`/
    `stddev`, found live on Lahman's `Fielding.ZR`; `kb_trends` builds the same kind of
    aggregate and had no equivalent guard)."""
    f = float(value or 0)
    return f if math.isfinite(f) else 0.0


def parse_money_series(result: ResultSet) -> tuple[list[SeriesPoint], list[SeriesPoint]]:
    names = [c.name for c in result.columns]
    sums, avgs = [], []
    for row in result.rows:
        row_dict = dict(zip(names, row, strict=True))
        period = str(row_dict["period"])
        sums.append(SeriesPoint(period=period, value=_finite_or_zero(row_dict["total"])))
        avgs.append(SeriesPoint(period=period, value=_finite_or_zero(row_dict["mean"])))
    return sums, avgs


def parse_top_value_shares(result: ResultSet) -> list[TopValueShare]:
    names = [c.name for c in result.columns]
    rows = [dict(zip(names, row, strict=True)) for row in result.rows]
    total = sum(r["frequency"] for r in rows) or 1
    return [TopValueShare(value=r["value"], share=r["frequency"] / total) for r in rows]


def growth_pct(series: list[SeriesPoint]) -> float | None:
    """Percentage change between the last two complete periods (R8): `None` without at least two
    points. The queries already exclude the current (incomplete) period."""
    if len(series) < 2:
        return None
    previous, last = series[-2].value, series[-1].value
    if previous == 0:
        return None
    return ((last - previous) / previous) * 100.0


async def compute_trends(
    builder: BoundedQueryBuilder,
    *,
    table: str,
    timestamp_column: str,
    estimated_rows: int,
    money_column: str | None,
    categorical_columns: list[str],
) -> TrendResult:
    plan = builder.plan(table, estimated_rows=estimated_rows)
    monthly = parse_series(await builder.run(build_monthly_counts_query(plan, timestamp_column)))
    daily = parse_series(await builder.run(build_daily_counts_query(plan, timestamp_column)))
    weekly = parse_series(await builder.run(build_weekly_counts_query(plan, timestamp_column)))

    monthly_sum: list[SeriesPoint] = []
    monthly_avg: list[SeriesPoint] = []
    if money_column is not None:
        money_result = await builder.run(
            build_monthly_money_query(plan, timestamp_column, money_column)
        )
        monthly_sum, monthly_avg = parse_money_series(money_result)

    top_values: dict[str, list[TopValueShare]] = {}
    for column in categorical_columns:
        result = await builder.run(build_top_values_share_query(plan, column))
        top_values[column] = parse_top_value_shares(result)

    return TrendResult(
        table=table,
        timestamp_column=timestamp_column,
        approximate=plan.approximate,
        monthly_counts=monthly,
        daily_counts=daily,
        monthly_money_sum=monthly_sum,
        monthly_money_avg=monthly_avg,
        top_values=top_values,
        growth_month_over_month_pct=growth_pct(monthly),
        growth_week_over_week_pct=growth_pct(weekly),
    )


__all__ = [
    "MIN_TABLE_ROWS",
    "MONTHLY_WINDOW_MONTHS",
    "DAILY_WINDOW_DAYS",
    "MAX_TOP_VALUES",
    "MAX_CATEGORICAL_DISTINCT",
    "SeriesPoint",
    "TopValueShare",
    "TrendResult",
    "build_monthly_counts_query",
    "build_daily_counts_query",
    "build_monthly_money_query",
    "build_top_values_share_query",
    "build_weekly_counts_query",
    "parse_series",
    "parse_money_series",
    "parse_top_value_shares",
    "growth_pct",
    "compute_trends",
]
