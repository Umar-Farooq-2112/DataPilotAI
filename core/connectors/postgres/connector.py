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
from psycopg.rows import dict_row

from core.connectors.base import (
    ColumnMeta,
    Limits,
    NotImplementedYet,
    QueryTimeout,
    QueryTooExpensive,
    ResultSet,
    RowDiff,
    RuleChecker,
    SchemaSnapshot,
    UndoUnsafeWrite,
    ValidatedSQL,
    ValidatedWriteSQL,
    WriteConflict,
    WritePreview,
    WriteResult,
    WriteRuleViolation,
    WriteSupportError,
)
from core.connectors.postgres.introspection import introspect as pg_introspect
from core.connectors.postgres.network import resolve_and_validate_host
from core.connectors.postgres.pool import ConnectParams, PoolRegistry, get_registry
from core.connectors.postgres.serialize import make_row_json_safe
from core.connectors.postgres.writes import diff_row, pk_value, write_fingerprint
from core.policy import faults

# R3: `pg_xact_status(xid8)` needs PostgreSQL >= 13 (xid8 and the function itself).
MIN_WRITE_SUPPORT_VERSION_NUM = 130_000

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
                self._fetch_rows(
                    conn, sql, limits.max_rows, statement_timeout_ms=limits.statement_timeout_ms
                ),
                timeout=timeout_s,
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
        self,
        conn: psycopg.AsyncConnection,
        sql: ValidatedSQL,
        max_rows: int,
        *,
        statement_timeout_ms: int,
    ) -> tuple[list[tuple[Any, ...]], list[tuple[str, str]]]:
        async with conn.cursor() as timeout_cur:
            # Server-side enforcement (not just the client-side asyncio.wait_for below, which is
            # only a backstop for a connection that stops responding entirely): `SET` doesn't
            # accept bind parameters, so `set_config(..., is_local=true)` scopes it to this query.
            await timeout_cur.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(statement_timeout_ms),),
            )
        async with conn.cursor(name="dp_read") as cur:
            await cur.execute(sql.normalized_sql, sql.params)
            rows = await cur.fetchmany(max_rows + 1)
            columns = [(d.name, d.type_display) for d in (cur.description or [])]
            return list(rows), columns

    async def _require_write_support(self, conn: psycopg.AsyncConnection) -> None:
        async with conn.cursor() as cur:
            await cur.execute("SHOW server_version_num")
            row = await cur.fetchone()
        version_num = int(row[0]) if row else 0
        if version_num < MIN_WRITE_SUPPORT_VERSION_NUM:
            raise WriteSupportError(
                f"server_version_num {version_num} is below the minimum "
                f"{MIN_WRITE_SUPPORT_VERSION_NUM} (PostgreSQL 13) required for exactly-once "
                "write reconciliation"
            )

    async def _set_write_session(
        self, conn: psycopg.AsyncConnection, *, statement_timeout_ms: int
    ) -> None:
        async with conn.cursor() as cur:
            # `SET` doesn't accept bind parameters at all; `set_config(..., is_local=true)` is
            # the parameterized equivalent of `SET LOCAL`.
            await cur.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(statement_timeout_ms),),
            )
            await cur.execute("SET LOCAL default_transaction_read_only = off")

    async def _fetch_before_images(
        self, conn: psycopg.AsyncConnection, sql: ValidatedWriteSQL, *, for_update: bool
    ) -> dict[tuple[Any, ...], dict[str, Any]]:
        if sql.select_before_sql is None:
            return {}
        statement = sql.select_before_sql + (" FOR UPDATE" if for_update else "")
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(statement, sql.params)
            before_rows = await cur.fetchall()
        return {_row_key(row, sql.pk_columns): row for row in before_rows}

    async def preview_write(
        self,
        sql: ValidatedWriteSQL,
        *,
        max_preview_rows: int,
        statement_timeout_ms: int,
        # No default (WS4 Part C item 2 defense-in-depth fix): a caller that bypasses confirmed-
        # rule checking must say so explicitly (`rule_checker=None`), never by omission.
        rule_checker: RuleChecker | None,
    ) -> WritePreview:
        async with self.connect("write") as conn:
            await self._require_write_support(conn)
            await self._set_write_session(conn, statement_timeout_ms=statement_timeout_ms)
            before_by_key = await self._fetch_before_images(conn, sql, for_update=False)

            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(f"{sql.normalized_sql} RETURNING *", sql.params)
                after_rows = await cur.fetchall()

            preview = _build_preview(sql, before_by_key, after_rows, max_preview_rows)
            faults.maybe_trigger("after_preview")
            if rule_checker is not None:
                preview = preview.model_copy(
                    update={"rule_results": await rule_checker(conn, preview)}
                )
            await conn.rollback()
            return preview

    async def apply_write(
        self,
        sql: ValidatedWriteSQL,
        *,
        expected_key_set_hash: str,
        statement_timeout_ms: int,
        rule_checker: RuleChecker | None,
        before_commit: Callable[[WriteResult, str], Awaitable[None]] | None = None,
    ) -> WriteResult:
        async with self.connect("write") as conn:
            await self._require_write_support(conn)
            await self._set_write_session(conn, statement_timeout_ms=statement_timeout_ms)
            before_by_key = await self._fetch_before_images(conn, sql, for_update=True)

            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(f"{sql.normalized_sql} RETURNING *", sql.params)
                after_rows = await cur.fetchall()

            preview = _build_preview(sql, before_by_key, after_rows, len(after_rows))
            if rule_checker is not None:
                preview = preview.model_copy(
                    update={"rule_results": await rule_checker(conn, preview)}
                )

            if preview.key_set_hash != expected_key_set_hash:
                await conn.rollback()
                raise WriteConflict(
                    "the affected rows changed between preview and apply", preview=preview
                )
            hard_violations = [r for r in preview.rule_results if not r.ok and not r.soft]
            if hard_violations:
                await conn.rollback()
                raise WriteRuleViolation(
                    "a confirmed rule was violated by the final write",
                    rule_results=preview.rule_results,
                )

            async with conn.cursor() as cur:
                await cur.execute("SELECT pg_current_xact_id()")
                xid8_row = await cur.fetchone()
            xid8 = str(xid8_row[0]) if xid8_row else ""

            result = WriteResult(
                affected_rows=preview.affected_count,
                key_set_hash=preview.key_set_hash,
                rows=preview.rows,
            )
            faults.maybe_trigger("before_customer_commit")
            if before_commit is not None:
                await before_commit(result, xid8)
            await conn.commit()
            faults.maybe_trigger("after_customer_commit")
            return result

    async def make_practice_copy(self) -> "PostgresConnector":
        raise NotImplementedYet("SPEC-012", "practice copies")

    async def xact_status(self, xid8: str) -> str | None:
        """R7: `SELECT pg_xact_status(xid8)` -> `'committed'`, `'aborted'`, `'in progress'`, or
        `NULL` (the transaction is too old for the server to still know, R7's `Unknown`)."""
        async with self.connect("write") as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT pg_xact_status(%s::xid8)", (xid8,))
                row = await cur.fetchone()
            await conn.rollback()
        return str(row[0]) if row and row[0] is not None else None


def _row_key(row: dict[str, Any], pk_columns: tuple[str, ...]) -> tuple[Any, ...]:
    return tuple(sorted(pk_value(row, pk_columns).items()))


def _build_preview(
    sql: ValidatedWriteSQL,
    before_by_key: dict[tuple[Any, ...], dict[str, Any]],
    after_rows: list[dict[str, Any]],
    max_rows: int,
) -> WritePreview:
    rows = []
    for after in after_rows[:max_rows]:
        pk = pk_value(after, sql.pk_columns)
        before = before_by_key.get(_row_key(after, sql.pk_columns))
        if sql.statement_kind == "delete":  # RETURNING gives the deleted rows
            rows.append(RowDiff(pk=pk, before=after, after=None, changed_columns=()))
        elif sql.statement_kind == "update" and before is None:
            raise UndoUnsafeWrite(
                f"UPDATE on {sql.table} changed a row with no before-image; undo could not "
                "restore it"
            )
        else:
            rows.append(diff_row(pk, before, after))
    key_set_hash = write_fingerprint(sql, after_rows)
    return WritePreview(
        statement_kind=sql.statement_kind,
        table=sql.table,
        affected_count=len(after_rows),
        rows=tuple(rows),
        truncated=len(after_rows) > max_rows,
        key_set_hash=key_set_hash,
    )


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
