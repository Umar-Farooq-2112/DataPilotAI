"""`BoundedQueryBuilder` (SPEC-008 R2): the only place analyzer SQL is composed, and the only path
by which it reaches a customer database (through `core/db_gateway`'s validator and
`core/connectors`, exactly like `core/engine/dbcontext.py`'s `db_read` path).

A table whose estimated row count exceeds `ANALYZER_FULL_SCAN_MAX_ROWS` is never scanned in full:
every query against it is built over `TABLESAMPLE BERNOULLI(p)` with
`p = min(100, 100 * sample_size / estimated_rows)`, and the result is marked `approximate`. Tables
at or under the cap may be scanned in full (needed for exact `count(*)` style checks), but every
row-returning query still carries a defensive `LIMIT`. All building here is pure (no I/O); `run()`
is the one place this module talks to a connection, and it does so only via
`core/db_gateway.gateway` + `core/connectors`, under a per-connection concurrency semaphore.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from core.common.secrets import SecretsStore
from core.common.settings import Settings
from core.connectors.base import (
    Connector,
    Limits,
    PoolTimeout,
    QueryTimeout,
    QueryTooExpensive,
    ResultSet,
)
from core.connectors.models import Connection
from core.db_gateway import gateway as db_gateway
from core.db_gateway.validator import SqlRejected, validate_sql
from core.engine.errors import PolicyBlocked, RetryableError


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
        if not self.needs_sampling:
            return self.table
        # `%.6g` avoids an overlong float literal while keeping enough precision that p stays
        # within [0, 100] and proportional to sample_rows/estimated_rows.
        return f"{self.table} TABLESAMPLE BERNOULLI({self.sample_percent:.6g})"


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
    """Escape hatch for a hand-composed query (e.g. a `LAG`/window query over a sampled subquery)
    that doesn't fit the generic `select_from` shape; still goes through the same `run()` path."""
    return BuiltQuery(sql=sql, params=dict(params or {}), approximate=approximate)


class BoundedQueryBuilder:
    """Executes `BuiltQuery`s against one connection, through the DB gateway's validator and
    connector (R2), under a per-connection concurrency cap and the analyzer's own timeout."""

    def __init__(
        self,
        *,
        secrets: SecretsStore,
        settings: Settings,
        connection: Connection,
        allowed_tables: frozenset[str],
    ) -> None:
        self._secrets = secrets
        self._settings = settings
        self._connection = connection
        self._allowed_tables = allowed_tables
        self._semaphore = asyncio.Semaphore(settings.analyzer_max_concurrency)
        self._connector: Connector | None = None

    def plan(self, table: str, *, estimated_rows: int) -> TableSamplingPlan:
        return plan_table_sampling(table, estimated_rows=estimated_rows, settings=self._settings)

    async def run(self, built: BuiltQuery, *, max_rows: int = 10_000) -> ResultSet:
        async with self._semaphore:
            try:
                validated = validate_sql(
                    built.sql, allowed_tables=self._allowed_tables, params=built.params
                )
            except SqlRejected as exc:
                raise PolicyBlocked(exc.message, code=exc.code) from exc

            if self._connector is None:
                self._connector = await db_gateway.build_connector(self._secrets, self._connection)

            limits = Limits(
                max_rows=max_rows,
                max_plan_cost=self._settings.db_max_plan_cost,
                max_plan_rows=self._settings.db_max_plan_rows,
                statement_timeout_ms=self._settings.analyzer_query_timeout_ms,
            )
            try:
                return await self._connector.run_read(validated, limits)
            except QueryTooExpensive as exc:
                raise PolicyBlocked(str(exc), code="query_too_expensive") from exc
            except QueryTimeout as exc:
                raise PolicyBlocked(str(exc), code="query_timeout") from exc
            except PoolTimeout as exc:
                raise RetryableError(str(exc), code="upstream_unavailable") from exc


__all__ = [
    "TableSamplingPlan",
    "plan_table_sampling",
    "BuiltQuery",
    "select_from",
    "raw_query",
    "BoundedQueryBuilder",
]
