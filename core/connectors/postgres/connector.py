"""`PostgresConnector` (SPEC-005 R1/R7): the `Connector` implementation for PostgreSQL.

Ties together network safety (R3), pooling (R5), the read path and its limits (R7), and
introspection (R8). `preview_write`/`apply_write`/`make_practice_copy` are stubs for SPEC-009
and SPEC-012.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Literal

import psycopg

from core.connectors.base import (
    ColumnMeta,
    Limits,
    NotImplementedYet,
    QueryTimeout,
    QueryTooExpensive,
    ResultSet,
    SchemaSnapshot,
    ValidatedSQL,
    WritePreview,
    WriteResult,
)
from core.connectors.postgres.introspection import introspect as pg_introspect
from core.connectors.postgres.network import resolve_and_validate_host
from core.connectors.postgres.pool import ConnectParams, PoolRegistry, get_registry
from core.connectors.postgres.serialize import make_row_json_safe

Login = Literal["read", "write"]

# A little headroom over the server-side statement_timeout so the server's own cancellation
# (which raises a catchable error) wins the race against the client-side watchdog whenever
# possible.
CLIENT_TIMEOUT_SLACK_MS = 2_000


@dataclass(frozen=True)
class PostgresConnectionConfig:
    connection_id: str
    host: str
    port: int
    dbname: str
    ssl_mode: str
    read_user: str
    read_password: str
    write_user: str | None = None
    write_password: str | None = None
    ssl_root_cert_path: str | None = None


class PostgresConnector:
    kind = "postgres"

    def __init__(
        self, config: PostgresConnectionConfig, *, registry: PoolRegistry | None = None
    ) -> None:
        self._config = config
        self._registry = registry or get_registry()

    async def _connect_params(self, login: Login) -> ConnectParams:
        config = self._config
        hostaddr = await resolve_and_validate_host(config.host, config.port)
        if login == "read":
            user, password = config.read_user, config.read_password
        else:
            if config.write_user is None or config.write_password is None:
                raise ValueError("no write login is configured for this connection")
            user, password = config.write_user, config.write_password
        return ConnectParams(
            host=config.host,
            hostaddr=hostaddr,
            port=config.port,
            dbname=config.dbname,
            user=user,
            password=password,
            sslmode=config.ssl_mode,
            sslrootcert=config.ssl_root_cert_path,
            read_only=(login == "read"),
        )

    @property
    def config(self) -> PostgresConnectionConfig:
        return self._config

    def connect(self, login: Login) -> "_LazyConnection":
        """A raw pooled connection for `login` ("read" or "write"), e.g. for the connection test
        checks in `core/connectors/postgres/checks.py`. Resolves params (and re-validates the
        host, R3) lazily, at the moment of use."""

        async def _factory() -> ConnectParams:
            return await self._connect_params(login)

        return _LazyConnection(self._registry, self._config.connection_id, login, _factory)

    async def introspect(self) -> SchemaSnapshot:
        async with self.connect("read") as conn:
            return await pg_introspect(conn)

    async def run_read(self, sql: ValidatedSQL, limits: Limits) -> ResultSet:
        async with self.connect("read") as conn:
            plan_cost, plan_rows = await self._check_plan(conn, sql)
            if plan_cost > limits.max_plan_cost or plan_rows > limits.max_plan_rows:
                raise QueryTooExpensive(
                    f"plan cost {plan_cost:.0f} (max {limits.max_plan_cost:.0f}) or "
                    f"estimated rows {plan_rows} (max {limits.max_plan_rows}) exceeds the limit"
                )
            return await self._execute(conn, sql, limits, plan_cost)

    async def _check_plan(
        self, conn: psycopg.AsyncConnection, sql: ValidatedSQL
    ) -> tuple[float, int]:
        explain_sql = f"EXPLAIN (FORMAT JSON) {sql.normalized_sql}"
        async with conn.cursor() as cur:
            await cur.execute(explain_sql, sql.params)
            row = await cur.fetchone()
        if row is None:
            raise QueryTooExpensive("EXPLAIN returned no plan")
        plan = row[0][0]["Plan"]
        return float(plan["Total Cost"]), int(plan["Plan Rows"])

    async def _execute(
        self, conn: psycopg.AsyncConnection, sql: ValidatedSQL, limits: Limits, plan_cost: float
    ) -> ResultSet:
        started = time.monotonic()
        timeout_s = (limits.statement_timeout_ms + CLIENT_TIMEOUT_SLACK_MS) / 1000
        try:
            rows, columns = await asyncio.wait_for(
                self._fetch_rows(conn, sql, limits.max_rows), timeout=timeout_s
            )
        except (TimeoutError, psycopg.errors.QueryCanceled) as exc:
            raise QueryTimeout(
                f"query did not finish within {limits.statement_timeout_ms}ms"
            ) from exc

        truncated = len(rows) > limits.max_rows
        kept_rows = rows[: limits.max_rows]

        column_truncated = [False] * len(columns)
        safe_rows: list[list[object]] = []
        for row in kept_rows:
            safe_row, per_col_truncated = make_row_json_safe(list(row))
            safe_rows.append(safe_row)
            column_truncated = [
                a or b for a, b in zip(column_truncated, per_col_truncated, strict=True)
            ]

        duration_ms = (time.monotonic() - started) * 1000
        column_meta = tuple(
            ColumnMeta(name=name, type=type_name, truncated=column_truncated[i])
            for i, (name, type_name) in enumerate(columns)
        )
        return ResultSet(
            columns=column_meta,
            rows=safe_rows,
            row_count=len(safe_rows),
            truncated=truncated,
            duration_ms=duration_ms,
            plan_cost=plan_cost,
        )

    async def _fetch_rows(
        self, conn: psycopg.AsyncConnection, sql: ValidatedSQL, max_rows: int
    ) -> tuple[list[tuple[Any, ...]], list[tuple[str, str]]]:
        async with conn.cursor(name="dp_read") as cur:
            await cur.execute(sql.normalized_sql, sql.params)
            rows = await cur.fetchmany(max_rows + 1)
            columns = [(d.name, d.type_display) for d in (cur.description or [])]
            return list(rows), columns

    async def preview_write(self, sql: ValidatedSQL) -> WritePreview:
        raise NotImplementedYet("SPEC-009", "write preview")

    async def apply_write(self, preview_id: str, idem_key: str) -> WriteResult:
        raise NotImplementedYet("SPEC-009", "apply write")

    async def make_practice_copy(self) -> "PostgresConnector":
        raise NotImplementedYet("SPEC-012", "practice copies")


class _LazyConnection:
    """Thin async context manager that resolves connection params (re-validating the host, R3)
    at the moment of use, then delegates to `PoolRegistry.connection`."""

    def __init__(
        self,
        registry: PoolRegistry,
        connection_id: str,
        login: Login,
        factory: Callable[[], Awaitable[ConnectParams]],
    ) -> None:
        self._registry = registry
        self._connection_id = connection_id
        self._login = login
        self._factory = factory
        self._cm: AbstractAsyncContextManager[psycopg.AsyncConnection] | None = None

    async def __aenter__(self) -> psycopg.AsyncConnection:
        params = await self._factory()
        cm: AbstractAsyncContextManager[psycopg.AsyncConnection] = self._registry.connection(
            self._connection_id, self._login, params
        )
        self._cm = cm
        return await cm.__aenter__()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool | None:
        assert self._cm is not None
        return await self._cm.__aexit__(exc_type, exc, tb)
