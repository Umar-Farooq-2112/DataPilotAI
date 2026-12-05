"""`kb_profile_table` (SPEC-008 R3): per-column statistics with no model calls. Query building and
result parsing are pure functions (unit-tested without a database); `profile_table` is the thin
async orchestrator that runs the built queries through a `BoundedQueryBuilder` (R2).

Every value here that might reach a later step (and so, eventually, a model prompt or the UI) is
either a statistic (a count, a mean) or a sample value drawn directly from the database — raw
sample values are not masked here (R4's masking happens where samples are prepared for a model or
the UI, `core/analyzer/meanings.py`), but this module never logs them (see module docstrings
there).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from core.analyzer.queries import BoundedQueryBuilder, BuiltQuery, TableSamplingPlan, select_from
from core.connectors.base import ColumnSnapshot, ResultSet, TableSnapshot

ColumnKind = Literal["numeric", "string", "date", "boolean", "other"]

_NUMERIC_HINTS = ("int", "numeric", "decimal", "float", "double", "real", "serial", "money")
_DATE_HINTS = ("timestamp", "date", "time")
_STRING_HINTS = ("char", "text", "uuid", "json", "enum")
_BOOLEAN_HINTS = ("bool",)

_TIMESTAMP_NAME_PREFERENCE = ("created_at", "order_date", "timestamp", "date")
_STATUS_NAME_HINTS = ("status", "state")
_MONEY_NAME_HINTS = ("amount", "price", "total", "cost", "fee", "balance", "paid")

MAX_TOP_VALUES = 10
MAX_SAMPLE_VALUES = 5
SAMPLE_VALUE_TRUNCATE_CHARS = 40


def classify_column(data_type: str) -> ColumnKind:
    lowered = data_type.lower()
    if lowered.endswith("[]"):
        # An array type's name always substring-matches one of the hints below (Postgres reports
        # `text[]`, `character varying[]`, `integer[]`, ...), misclassifying it as that scalar
        # kind - a real bug (found profiling a Pagila `text[]` "special_features" column): string
        # aggregates like `LENGTH()` don't apply to an array and 500'd with "function length(text
        # []) does not exist". Array element statistics aren't modeled here; "other" at least
        # profiles (count/distinct/min/max all still work via array ordering) without crashing.
        return "other"
    if any(hint in lowered for hint in _BOOLEAN_HINTS):
        return "boolean"
    if any(hint in lowered for hint in _DATE_HINTS):
        return "date"
    if any(hint in lowered for hint in _NUMERIC_HINTS):
        return "numeric"
    if any(hint in lowered for hint in _STRING_HINTS):
        return "string"
    return "other"


class TopValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: Any
    frequency: int


class ColumnProfile(BaseModel):
    """One column's profile (R3)."""

    model_config = ConfigDict(frozen=True)

    name: str
    kind: ColumnKind
    null_rate: float
    distinct_count: int
    distinct_count_approximate: bool
    min_value: Any = None
    max_value: Any = None
    top_values: list[TopValue] = []
    sample_values: list[str] = []
    # string
    min_length: int | None = None
    max_length: int | None = None
    avg_length: float | None = None
    # numeric
    mean: float | None = None
    stddev: float | None = None
    p50: float | None = None
    p95: float | None = None


class TableProfile(BaseModel):
    """One table's profile (R3): per-column profiles plus the table-level candidates."""

    model_config = ConfigDict(frozen=True)

    table: str
    estimated_rows: int
    approximate: bool
    columns: list[ColumnProfile]
    candidate_timestamp_column: str | None
    candidate_status_columns: list[str]
    candidate_money_columns: list[str]


# ---- Query building (pure) ---------------------------------------------------------------------


def build_stats_query(
    plan: TableSamplingPlan, column: ColumnSnapshot, kind: ColumnKind
) -> BuiltQuery:
    quoted = f'"{column.name}"'
    parts = [
        f"count(*) FILTER (WHERE {quoted} IS NULL) AS null_count",
        "count(*) AS total_count",
        f"count(DISTINCT {quoted}) AS distinct_count",
    ]
    if kind in ("numeric", "date", "string"):
        # Postgres has no built-in MIN/MAX aggregate for boolean, nor for most types
        # `classify_column` can't place ("other": bytea, json/jsonb, geometric/network types, ...)
        # - two real bugs found profiling real databases end to end ("function min(bytea) does
        # not exist" on a Northwind `bytea` "picture" column, then "function min(boolean) does
        # not exist" on a Pagila `boolean` "activebool" column) - so only ask for it when the kind
        # is one of the three known to always support it.
        parts += [f"min({quoted}) AS min_value", f"max({quoted}) AS max_value"]
    if kind == "numeric":
        parts += [
            f"avg({quoted}::numeric) AS mean",
            f"stddev({quoted}::numeric) AS stddev",
            f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {quoted}::numeric) AS p50",
            f"percentile_cont(0.95) WITHIN GROUP (ORDER BY {quoted}::numeric) AS p95",
        ]
    if kind == "string":
        parts += [
            f"min(length({quoted})) AS min_length",
            f"max(length({quoted})) AS max_length",
            f"avg(length({quoted})::numeric) AS avg_length",
        ]
    return select_from(plan, ", ".join(parts))


def build_top_values_query(plan: TableSamplingPlan, column: ColumnSnapshot) -> BuiltQuery:
    quoted = f'"{column.name}"'
    return select_from(
        plan,
        f"{quoted} AS value, count(*) AS frequency",
        where=f"{quoted} IS NOT NULL",
        group_by=quoted,
        order_by="frequency DESC",
        limit=MAX_TOP_VALUES,
    )


def build_sample_values_query(plan: TableSamplingPlan, column: ColumnSnapshot) -> BuiltQuery:
    quoted = f'"{column.name}"'
    return select_from(
        plan,
        f"DISTINCT {quoted} AS value",
        where=f"{quoted} IS NOT NULL",
        limit=MAX_SAMPLE_VALUES,
    )


# ---- Result parsing (pure) ----------------------------------------------------------------------


def _row_as_dict(result: ResultSet) -> dict[str, Any]:
    names = [c.name for c in result.columns]
    if not result.rows:
        return {}
    return dict(zip(names, result.rows[0], strict=True))


def parse_column_profile(
    column: ColumnSnapshot,
    kind: ColumnKind,
    *,
    stats: ResultSet,
    top_values: ResultSet,
    samples: ResultSet,
    approximate: bool,
) -> ColumnProfile:
    stats_row = _row_as_dict(stats)
    total = int(stats_row.get("total_count") or 0)
    nulls = int(stats_row.get("null_count") or 0)
    null_rate = (nulls / total) if total else 0.0
    distinct_count = int(stats_row.get("distinct_count") or 0)

    top_value_names = [c.name for c in top_values.columns]
    top = [
        TopValue(
            value=dict(zip(top_value_names, row, strict=True))["value"],
            frequency=dict(zip(top_value_names, row, strict=True))["frequency"],
        )
        for row in top_values.rows
    ]

    sample_names = [c.name for c in samples.columns]
    sample_values = [
        str(dict(zip(sample_names, row, strict=True))["value"])[:SAMPLE_VALUE_TRUNCATE_CHARS]
        for row in samples.rows
    ]

    return ColumnProfile(
        name=column.name,
        kind=kind,
        null_rate=null_rate,
        distinct_count=distinct_count,
        distinct_count_approximate=approximate,
        min_value=stats_row.get("min_value"),
        max_value=stats_row.get("max_value"),
        top_values=top,
        sample_values=sample_values,
        min_length=stats_row.get("min_length"),
        max_length=stats_row.get("max_length"),
        avg_length=float(stats_row["avg_length"])
        if stats_row.get("avg_length") is not None
        else None,
        mean=float(stats_row["mean"]) if stats_row.get("mean") is not None else None,
        stddev=float(stats_row["stddev"]) if stats_row.get("stddev") is not None else None,
        p50=float(stats_row["p50"]) if stats_row.get("p50") is not None else None,
        p95=float(stats_row["p95"]) if stats_row.get("p95") is not None else None,
    )


# ---- Table-level candidates (pure) ---------------------------------------------------------------


def candidate_timestamp_column(
    columns: list[ColumnSnapshot], profiles: dict[str, ColumnProfile]
) -> str | None:
    date_columns = [c.name for c in columns if profiles[c.name].kind == "date"]
    if not date_columns:
        return None
    for preferred in _TIMESTAMP_NAME_PREFERENCE:
        for name in date_columns:
            if name.lower() == preferred:
                return name

    # else: widest range, fewest nulls
    def _score(name: str) -> tuple[float, float]:
        profile = profiles[name]
        widest = 0.0
        if profile.min_value is not None and profile.max_value is not None:
            try:
                widest = (profile.max_value - profile.min_value).total_seconds()
            except (TypeError, AttributeError):
                widest = 0.0
        return (-widest, profile.null_rate)

    return min(date_columns, key=_score)


def candidate_status_columns(
    columns: list[ColumnSnapshot], profiles: dict[str, ColumnProfile]
) -> list[str]:
    result = []
    for column in columns:
        profile = profiles[column.name]
        name_hint = any(hint in column.name.lower() for hint in _STATUS_NAME_HINTS)
        shape_hint = profile.kind == "string" and 1 < profile.distinct_count <= 20
        if name_hint or shape_hint:
            result.append(column.name)
    return result


def candidate_money_columns(
    columns: list[ColumnSnapshot], profiles: dict[str, ColumnProfile]
) -> list[str]:
    return [
        c.name
        for c in columns
        if profiles[c.name].kind == "numeric"
        and any(hint in c.name.lower() for hint in _MONEY_NAME_HINTS)
    ]


# ---- Orchestration (async; needs a live connection) ----------------------------------------------


async def profile_table(
    builder: BoundedQueryBuilder,
    table: TableSnapshot,
    *,
    estimated_rows: int,
    max_rows: int,
) -> TableProfile:
    plan = builder.plan(table.qualified_name, estimated_rows=estimated_rows)
    profiles: dict[str, ColumnProfile] = {}
    for column in table.columns:
        kind = classify_column(column.data_type)
        stats = await builder.run(build_stats_query(plan, column, kind), max_rows=1)
        top_values = await builder.run(
            build_top_values_query(plan, column), max_rows=MAX_TOP_VALUES
        )
        samples = await builder.run(
            build_sample_values_query(plan, column), max_rows=MAX_SAMPLE_VALUES
        )
        profiles[column.name] = parse_column_profile(
            column,
            kind,
            stats=stats,
            top_values=top_values,
            samples=samples,
            approximate=plan.approximate,
        )

    return TableProfile(
        table=table.qualified_name,
        estimated_rows=estimated_rows,
        approximate=plan.approximate,
        columns=list(profiles.values()),
        candidate_timestamp_column=candidate_timestamp_column(list(table.columns), profiles),
        candidate_status_columns=candidate_status_columns(list(table.columns), profiles),
        candidate_money_columns=candidate_money_columns(list(table.columns), profiles),
    )


__all__ = [
    "ColumnKind",
    "classify_column",
    "TopValue",
    "ColumnProfile",
    "TableProfile",
    "build_stats_query",
    "build_top_values_query",
    "build_sample_values_query",
    "parse_column_profile",
    "candidate_timestamp_column",
    "candidate_status_columns",
    "candidate_money_columns",
    "profile_table",
    "MAX_TOP_VALUES",
    "MAX_SAMPLE_VALUES",
    "SAMPLE_VALUE_TRUNCATE_CHARS",
]
