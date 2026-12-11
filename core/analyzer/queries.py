"""`BoundedQueryBuilder` (SPEC-008 R2): the only place analyzer SQL is composed. Building is pure
(no I/O); `run()` executes a built query through an injected `QueryExecutor` - in production this
is always `ctx.db` (`core/engine/dbcontext.py`'s `EngineDbContext`), so analyzer code itself never
imports `core.db_gateway`/`core.connectors` and never bypasses the validator, the `EXPLAIN` cost
cap or the statement timeout `ctx.db` already enforces (the hard rule in `CLAUDE.md`: nodes use
`ctx.db`, they never call a database directly - and `core/analyzer` is code a node calls, not a
node itself, so the same rule applies one layer down).

A table whose estimated row count exceeds `ANALYZER_FULL_SCAN_MAX_ROWS` is never scanned in full:
every query against it is built over `TABLESAMPLE BERNOULLI(p)` with
`p = min(100, 100 * sample_size / estimated_rows)`, and the result is marked `approximate`. Tables
at or under the cap may be scanned in full (needed for exact `count(*)` style checks), but every
row-returning query still carries a defensive `LIMIT`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from core.common.settings import Settings
from core.connectors.base import ResultSet, quote_qualified_name


@runtime_checkable
class QueryExecutor(Protocol):
    """Exactly `ctx.db`'s shape (`core/blocks/base.py`'s `StepContext.db`, concretely
    `EngineDbContext.run_select`): validates, runs through the gateway and connector, and
    translates gateway/connector errors into engine errors, all before this protocol is ever
    reached."""

    async def run_select(
        self, sql: str, params: dict[str, object], *, max_rows: int, timeout_s: int
    ) -> ResultSet: ...


@dataclass(frozen=True)
class TableSamplingPlan:
    """How one table is read for this query (R2): whether it needs `TABLESAMPLE` and at what
    percent, so every caller computes this the same way and every result can carry `approximate`
    consistently."""

    table: str  # "schema.table"
    estimated_rows: int
    sample_rows: int
    full_scan_max_rows: int

    @property
    def needs_sampling(self) -> bool:
        return self.estimated_rows > self.full_scan_max_rows

    @property
    def sample_percent(self) -> float:
        if not self.needs_sampling or self.estimated_rows <= 0:
            return 100.0
        return min(100.0, 100.0 * self.sample_rows / self.estimated_rows)

    @property
    def approximate(self) -> bool:
        return self.needs_sampling

    @property
    def source_sql(self) -> str:
        """The FROM-clause fragment: the bare table, or the table with `TABLESAMPLE BERNOULLI(p)`
        appended, when it needs sampling."""
        quoted = quote_qualified_name(self.table)
        if not self.needs_sampling:
            return quoted
        # `%.6g` avoids an overlong float literal while keeping enough precision that p stays
        # within [0, 100] and proportional to sample_rows/estimated_rows.
        return f"{quoted} TABLESAMPLE BERNOULLI({self.sample_percent:.6g})"

    def aliased_source_sql(self, alias: str) -> str:
        """Like `source_sql`, but with a table alias - needed by any FROM clause that joins this
        plan's table against another (R6's overlap check). Postgres requires the alias *before*
        `TABLESAMPLE`, not after (`table AS alias TABLESAMPLE method(args)`), so this cannot be
        built by appending the alias to `source_sql`'s own string."""
        quoted = quote_qualified_name(self.table)
        if not self.needs_sampling:
            return f"{quoted} AS {alias}"
        return f"{quoted} AS {alias} TABLESAMPLE BERNOULLI({self.sample_percent:.6g})"


def plan_table_sampling(
    table: str, *, estimated_rows: int, settings: Settings
) -> TableSamplingPlan:
    return TableSamplingPlan(
        table=table,
        estimated_rows=estimated_rows,
        sample_rows=settings.analyzer_sample_rows,
        full_scan_max_rows=settings.analyzer_full_scan_max_rows,
    )


@dataclass(frozen=True)
class BuiltQuery:
    """SQL text plus bound parameters (R2.6: never spliced into the text) and whether its source
    was sampled."""

    sql: str
    params: dict[str, Any] = field(default_factory=dict)
    approximate: bool = False


def select_from(
    plan: TableSamplingPlan,
    select_list: str,
    *,
    where: str | None = None,
    group_by: str | None = None,
    order_by: str | None = None,
    limit: int | None = None,
    params: dict[str, Any] | None = None,
) -> BuiltQuery:
    """The one general-purpose composer every analyzer component uses to build a bounded `SELECT`
    (R2). `select_list`/`where`/`group_by`/`order_by` are literal SQL fragments written by trusted
    analyzer code, never from customer data; customer-supplied values only ever enter as bound
    `params` (R2.6), never interpolated into the fragments themselves. `plan.source_sql` already
    guarantees boundedness (it carries `TABLESAMPLE` whenever the table is over the full-scan cap,
    R2), so this composer never needs its own separate "is this bounded" check."""
    clauses = [f"SELECT {select_list} FROM {plan.source_sql}"]
    if where:
        clauses.append(f"WHERE {where}")
    if group_by:
        clauses.append(f"GROUP BY {group_by}")
    if order_by:
        clauses.append(f"ORDER BY {order_by}")
    if limit is not None:
        clauses.append(f"LIMIT {int(limit)}")
    return BuiltQuery(
        sql=" ".join(clauses), params=dict(params or {}), approximate=plan.approximate
    )


def raw_query(
    sql: str, *, params: dict[str, Any] | None = None, approximate: bool = False
) -> BuiltQuery:
    """Escape hatch for a hand-composed query (e.g. a relationship overlap check with a subquery)
    that doesn't fit the generic `select_from` shape; still goes through the same `run()` path."""
    return BuiltQuery(sql=sql, params=dict(params or {}), approximate=approximate)


class BoundedQueryBuilder:
    """Executes `BuiltQuery`s through an injected `QueryExecutor` (always `ctx.db` in production),
    under a per-connection concurrency cap and the analyzer's own timeout (R2)."""

    def __init__(self, *, executor: QueryExecutor, settings: Settings) -> None:
        self._executor = executor
        self._settings = settings
        self._semaphore = asyncio.Semaphore(settings.analyzer_max_concurrency)

    def plan(self, table: str, *, estimated_rows: int) -> TableSamplingPlan:
        return plan_table_sampling(table, estimated_rows=estimated_rows, settings=self._settings)

    async def run(self, built: BuiltQuery, *, max_rows: int = 10_000) -> ResultSet:
        async with self._semaphore:
            timeout_s = max(1, self._settings.analyzer_query_timeout_ms // 1000)
            return await self._executor.run_select(
                built.sql, built.params, max_rows=max_rows, timeout_s=timeout_s
            )


__all__ = [
    "QueryExecutor",
    "TableSamplingPlan",
    "plan_table_sampling",
    "BuiltQuery",
    "select_from",
    "raw_query",
    "BoundedQueryBuilder",
]
