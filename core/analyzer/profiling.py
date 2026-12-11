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

import math
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from core.analyzer.queries import (
    BoundedQueryBuilder,
    BuiltQuery,
    TableSamplingPlan,
    raw_query,
    select_from,
)
from core.connectors.base import ColumnSnapshot, ResultSet, TableSnapshot

ColumnKind = Literal["numeric", "string", "date", "boolean", "other"]
DistinctCountSource = Literal["exact_scan", "sampled_raw", "pg_stats"]

# ADR-016: WS1's baseline measured raw sampled `COUNT(DISTINCT)` at 89.3% relative error on a
# high-cardinality planted column, vs. 0% error from Postgres's own free `pg_stats.n_distinct`
# (populated by `ANALYZE`) on the same data. `pg_stats` is itself sample-based and only refreshed
# on `ANALYZE`/autovacuum, so it is only trusted when "fresh enough" - a declared judgment call,
# not a measured-optimal value (same caveat as `UNIQUE_APPROXIMATE_CONFIDENCE_PENALTY` below it in
# `core/analyzer/rules/miners.py`): revisit if a future eval finds this threshold wrong.
PG_STATS_FRESHNESS_MAX_AGE = timedelta(days=7)

_NUMERIC_HINTS = ("int", "numeric", "decimal", "float", "double", "real", "serial", "money")
_DATE_HINTS = ("timestamp", "date", "time")
_STRING_HINTS = ("char", "text", "uuid", "json", "enum")
_BOOLEAN_HINTS = ("bool",)
# `uuid` and `json`/`jsonb` are classified "string" above (valid for masking/sampling/top-values),
# but Postgres has no built-in MIN/MAX or length() aggregate for either - the same class of bug
# `build_stats_query`'s kind-allowlist below already exists for (bytea, boolean), just two more
# types nobody had hit yet: "function min(uuid) does not exist" found live profiling AdventureWorks
# (a `rowguid` UUID column).
_STRING_AGGREGATE_UNSUPPORTED_HINTS = ("uuid", "json")
# `xml` has no equality operator in Postgres at all - DISTINCT, GROUP BY and `=` all fail on it.
# Same for every geometric type ("could not identify an equality operator for type point" found
# live profiling airlines's `coordinates` column) - none of `point`/`line`/`lseg`/`box`/`path`/
# `polygon`/`circle` has a built-in `=`.
_NO_EQUALITY_HINTS = ("xml", "point", "line", "lseg", "box", "path", "polygon", "circle")
# Types that DO support equality/comparison (so they're not in `_NO_EQUALITY_HINTS`) but still
# aren't `numeric`/`date`/`string`/`boolean` for aggregate purposes, and whose name happens to
# contain a `_NUMERIC_HINTS` substring by coincidence - `"int" in "interval"` is true
# (`interval`), so `classify_column` misclassified it as `numeric` and `AVG(CAST(... AS
# numeric))` 500'd with "cannot cast type interval to numeric" (found live profiling airlines's
# `scheduled_duration` column, right after `point`'s own substring-collision bug with the same
# `"int"` hint). Forced to "other" the same early way as `_NO_EQUALITY_HINTS`, in `classify_column`.
_FALSE_NUMERIC_MATCH_HINTS = ("interval",)


def supports_equality(data_type: str) -> bool:
    return not any(hint in data_type.lower() for hint in _NO_EQUALITY_HINTS)

_TIMESTAMP_NAME_PREFERENCE = ("created_at", "order_date", "timestamp", "date")
_STATUS_NAME_HINTS = ("status", "state")
_MONEY_NAME_HINTS = ("amount", "price", "total", "cost", "fee", "balance", "paid")

MAX_TOP_VALUES = 10
MAX_SAMPLE_VALUES = 5
SAMPLE_VALUE_TRUNCATE_CHARS = 40


def classify_column(data_type: str) -> ColumnKind:
    lowered = data_type.lower()
    if any(hint in lowered for hint in _NO_EQUALITY_HINTS):
        # Checked before every hint below, not just folded into "other" by falling through: plain
        # substring matching means `"int" in "point"` is true (`po-int`), so without this early
        # return `point` was classified "numeric" and `build_stats_query` asked for `min(point)`/
        # `avg(point)` - "function min(point) does not exist" found live profiling airlines's
        # `coordinates` column, right after fixing `point`'s separate equality-operator bug the
        # same way. `xml` has no such accidental substring collision today, but keeping every
        # no-equality type on this one early-return path means a future one can't grow the same
        # bug twice.
        return "other"
    if any(hint in lowered for hint in _FALSE_NUMERIC_MATCH_HINTS):
        return "other"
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
    distinct_count_source: DistinctCountSource = "exact_scan"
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
    ]
    # `xml` has no equality operator at all in Postgres (a documented limitation, not a version
    # quirk: it can't be compared, DISTINCT'd or GROUP BY'd) - "could not identify an equality
    # operator for type xml" found live profiling AdventureWorks's `Resume` column. Unlike the
    # min/max/length gates below, this one applies to every column regardless of `kind`, since
    # `count(DISTINCT ...)` is otherwise unconditional. `build_top_values_query` (GROUP BY) and
    # `build_sample_values_query` (DISTINCT) hit the same limitation and are guarded the same way
    # where they're called, in `profile_table` below.
    if supports_equality(column.data_type):
        parts.append(f"count(DISTINCT {quoted}) AS distinct_count")
    string_supports_aggregates = kind == "string" and not any(
        hint in column.data_type.lower() for hint in _STRING_AGGREGATE_UNSUPPORTED_HINTS
    )
    if kind in ("numeric", "date") or string_supports_aggregates:
        # Postgres has no built-in MIN/MAX aggregate for boolean, uuid or json/jsonb, nor for most
        # types `classify_column` can't place ("other": bytea, geometric/network types, ...) - real
        # bugs found profiling real databases end to end ("function min(bytea) does not exist" on
        # a Northwind `bytea` "picture" column, "function min(boolean) does not exist" on a Pagila
        # `boolean` "activebool" column, "function min(uuid) does not exist" on an AdventureWorks
        # `uuid` "rowguid" column) - so only ask for it when the type is actually known to support
        # it, not just whatever `classify_column` groups it under for other purposes.
        parts += [f"min({quoted}) AS min_value", f"max({quoted}) AS max_value"]
    if kind == "numeric":
        parts += [
            f"avg({quoted}::numeric) AS mean",
            f"stddev({quoted}::numeric) AS stddev",
            f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {quoted}::numeric) AS p50",
            f"percentile_cont(0.95) WITHIN GROUP (ORDER BY {quoted}::numeric) AS p95",
        ]
    if string_supports_aggregates:
        parts += [
            f"min(length({quoted})) AS min_length",
            f"max(length({quoted})) AS max_length",
            f"avg(length({quoted})::numeric) AS avg_length",
        ]
    return select_from(plan, ", ".join(parts))


def build_pg_stats_distinct_query(schema: str, table: str, column: str) -> BuiltQuery:
    """ADR-016: Postgres's own free `n_distinct` estimate (populated by `ANALYZE`) for one
    column, read through `pg_catalog.pg_stats` - allowed past the system-schema block in
    `core/db_gateway/validator.py` only for this exact, column-restricted shape (never
    `most_common_vals`/`histogram_bounds`, which carry real customer values)."""
    return raw_query(
        "SELECT n_distinct FROM pg_catalog.pg_stats "
        "WHERE schemaname = :schema AND tablename = :table AND attname = :column",
        params={"schema": schema, "table": table, "column": column},
    )


def build_pg_stats_freshness_query(schema: str, table: str) -> BuiltQuery:
    """ADR-016: when a table was last `ANALYZE`d (manually or by autovacuum), to judge whether
    its `pg_stats` row is fresh enough to trust as a distinct-count estimator."""
    return raw_query(
        "SELECT last_analyze, last_autoanalyze FROM pg_catalog.pg_stat_user_tables "
        "WHERE schemaname = :schema AND relname = :table",
        params={"schema": schema, "table": table},
    )


def _parse_db_timestamp(value: datetime | str | None) -> datetime | None:
    """A timestamp read back through `ctx.db`/`QueryExecutor` (real bug found wiring this up:
    `PostgresConnector._execute` always runs rows through `make_row_json_safe`, which turns every
    `datetime` into its ISO string before it ever reaches analyzer code - `ResultSet` never
    carries a live `datetime` object in production, only in a hand-built test `ResultSet`)."""
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


def pg_stats_is_fresh(
    last_analyze: datetime | str | None, last_autoanalyze: datetime | str | None, *, now: datetime
) -> bool:
    """ADR-016: fresh means `ANALYZE` (manual or auto) ran at all, and not more than
    `PG_STATS_FRESHNESS_MAX_AGE` ago. Neither timestamp set means the table was never analyzed -
    `pg_stats` would have no row for it either, but this is checked independently so a caller
    doesn't need to special-case "no row" vs. "stale row"."""
    candidates = [
        t for t in (_parse_db_timestamp(last_analyze), _parse_db_timestamp(last_autoanalyze))
        if t is not None
    ]
    if not candidates:
        return False
    return (now - max(candidates)) <= PG_STATS_FRESHNESS_MAX_AGE


def estimate_distinct_from_pg_stats(n_distinct: float, estimated_rows: int) -> int:
    """Postgres reports `pg_stats.n_distinct` as an absolute count when positive, or as
    `-(distinct/total)` when negative (near-unique columns, where an absolute count would be
    unstable across `ANALYZE` runs) - convert to an absolute estimate either way."""
    if n_distinct < 0:
        return round(-n_distinct * estimated_rows)
    return round(n_distinct)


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
    # `DISTINCT` needs an equality operator, which `xml` doesn't have (see `supports_equality`);
    # a plain (possibly duplicate-containing) sample is still useful there and needs no equality.
    select_list = f"{quoted} AS value" if not supports_equality(column.data_type) else (
        f"DISTINCT {quoted} AS value"
    )
    return select_from(
        plan,
        select_list,
        where=f"{quoted} IS NOT NULL",
        limit=MAX_SAMPLE_VALUES,
    )


# ---- Result parsing (pure) ----------------------------------------------------------------------


def _row_as_dict(result: ResultSet) -> dict[str, Any]:
    names = [c.name for c in result.columns]
    if not result.rows:
        return {}
    return dict(zip(names, result.rows[0], strict=True))


def _finite_or_none(value: Any) -> float | None:
    """`float('inf')`/`-inf`/`nan` are real values Postgres can return from `avg`/`stddev`/
    `min`/`max` on a `double precision` column that itself stores one (not a computation bug -
    found live profiling Lahman's `Fielding.ZR` column) - but none of them are valid JSON (RFC
    8259 has no token for them; Python's own `json.dumps` writes the non-standard literal
    `Infinity`, which Postgres's strict `jsonb` parser then rejects: "invalid input syntax for
    type json, Token \"Infinity\" is invalid"). That crash happened outside the step's own error
    handling (in the engine's post-success persistence, not step execution), so it took the
    worker process down instead of just failing the one step - converting to `None` here, right
    where the DB value first enters Python, is cheaper and more correct than trying to catch it
    downstream."""
    f = float(value)
    return f if math.isfinite(f) else None


def parse_column_profile(
    column: ColumnSnapshot,
    kind: ColumnKind,
    *,
    stats: ResultSet,
    top_values: ResultSet,
    samples: ResultSet,
    approximate: bool,
    estimated_rows: int = 0,
    pg_stats_n_distinct: float | None = None,
    pg_stats_fresh: bool = False,
) -> ColumnProfile:
    stats_row = _row_as_dict(stats)
    total = int(stats_row.get("total_count") or 0)
    nulls = int(stats_row.get("null_count") or 0)
    null_rate = (nulls / total) if total else 0.0
    distinct_count = int(stats_row.get("distinct_count") or 0)
    distinct_count_source: DistinctCountSource = "exact_scan"
    if approximate:
        # ADR-016: raw sampled COUNT(DISTINCT) (kept as the fallback) measured 89.3% relative
        # error on a high-cardinality planted column; pg_stats.n_distinct matched exactly on the
        # same data. Prefer pg_stats when its row is fresh enough to trust; otherwise fall back
        # to the sampled count rather than silently reusing a stale statistic.
        distinct_count_source = "sampled_raw"
        if pg_stats_fresh and pg_stats_n_distinct is not None:
            distinct_count = estimate_distinct_from_pg_stats(pg_stats_n_distinct, estimated_rows)
            distinct_count_source = "pg_stats"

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
        distinct_count_source=distinct_count_source,
        min_value=_finite_or_none(stats_row["min_value"])
        if isinstance(stats_row.get("min_value"), float)
        else stats_row.get("min_value"),
        max_value=_finite_or_none(stats_row["max_value"])
        if isinstance(stats_row.get("max_value"), float)
        else stats_row.get("max_value"),
        top_values=top,
        sample_values=sample_values,
        min_length=stats_row.get("min_length"),
        max_length=stats_row.get("max_length"),
        avg_length=_finite_or_none(stats_row["avg_length"])
        if stats_row.get("avg_length") is not None
        else None,
        mean=_finite_or_none(stats_row["mean"]) if stats_row.get("mean") is not None else None,
        stddev=_finite_or_none(stats_row["stddev"])
        if stats_row.get("stddev") is not None
        else None,
        p50=_finite_or_none(stats_row["p50"]) if stats_row.get("p50") is not None else None,
        p95=_finite_or_none(stats_row["p95"]) if stats_row.get("p95") is not None else None,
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

    # ADR-016: one table-level freshness check (not per-column) decides whether pg_stats is
    # trusted as the distinct-count estimator for every column of this table.
    pg_stats_fresh = False
    if plan.approximate:
        freshness = await builder.run(
            build_pg_stats_freshness_query(table.schema_name, table.name), max_rows=1
        )
        freshness_row = _row_as_dict(freshness)
        pg_stats_fresh = pg_stats_is_fresh(
            freshness_row.get("last_analyze"),
            freshness_row.get("last_autoanalyze"),
            now=datetime.now(UTC),
        )

    profiles: dict[str, ColumnProfile] = {}
    for column in table.columns:
        kind = classify_column(column.data_type)
        stats = await builder.run(build_stats_query(plan, column, kind), max_rows=1)
        # `GROUP BY` (top values) needs the same equality operator `xml` doesn't have; there is no
        # meaningful frequency count to run instead, so this one is skipped outright rather than
        # degraded like the sample-values query above.
        top_values = (
            await builder.run(build_top_values_query(plan, column), max_rows=MAX_TOP_VALUES)
            if supports_equality(column.data_type)
            else ResultSet(columns=(), rows=[], row_count=0, truncated=False, duration_ms=0)
        )
        samples = await builder.run(
            build_sample_values_query(plan, column), max_rows=MAX_SAMPLE_VALUES
        )
        pg_stats_n_distinct: float | None = None
        if plan.approximate and pg_stats_fresh:
            pg_stats_result = await builder.run(
                build_pg_stats_distinct_query(table.schema_name, table.name, column.name),
                max_rows=1,
            )
            raw_n_distinct = _row_as_dict(pg_stats_result).get("n_distinct")
            if raw_n_distinct is not None:
                pg_stats_n_distinct = float(raw_n_distinct)
        profiles[column.name] = parse_column_profile(
            column,
            kind,
            stats=stats,
            top_values=top_values,
            samples=samples,
            approximate=plan.approximate,
            estimated_rows=estimated_rows,
            pg_stats_n_distinct=pg_stats_n_distinct,
            pg_stats_fresh=pg_stats_fresh,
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
    "DistinctCountSource",
    "classify_column",
    "supports_equality",
    "TopValue",
    "ColumnProfile",
    "TableProfile",
    "build_stats_query",
    "build_pg_stats_distinct_query",
    "build_pg_stats_freshness_query",
    "pg_stats_is_fresh",
    "estimate_distinct_from_pg_stats",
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
    "PG_STATS_FRESHNESS_MAX_AGE",
]
