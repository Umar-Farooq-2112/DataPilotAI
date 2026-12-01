"""Practice scratch-database copy (SPEC-012 R2/R4/R5/R9/R10): orchestrates `admin.py`
(CREATE/DROP DATABASE), `copy.py` (the `COPY` stream) and `core/practice/ddl.py` (schema DDL)
against a platform-controlled server (`PRACTICE_ADMIN_URL`), reached only through the read login
of the source connection — the write login's secret is never loaded (R9).

Lives under `core/connectors/postgres` (not `core/practice`, which the `.importlinter` "psycopg
only in core.connectors and core.common.db" contract forbids from ever reaching `psycopg`, even
transitively): `core/db_gateway/gateway.py` is the one sanctioned bridge `core/engine` and
`core/practice` call through (see its `create_practice_copy`/`destroy_practice_copy`/
`practice_scratch_connector` functions).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from core.connectors.base import SchemaSnapshot, TableSnapshot
from core.connectors.postgres import admin
from core.connectors.postgres.connector import PostgresConnectionConfig, PostgresConnector
from core.connectors.postgres.copy import copy_table
from core.policy.rule_checks import ConfirmedRule
from core.practice.ddl import DdlWarning, generate_ddl, quote_ident
from core.practice.select import TableLimitExceeded, select_tables

LargeTablePolicy = Literal["fail", "recent"]

# Heuristic candidate columns for "the most recent rows" (R5's `recent` policy) when a table has
# no better signal; checked in order, first match wins.
_RECENT_CANDIDATE_COLUMNS = ("updated_at", "occurred_at", "created_at", "inserted_at")


class TableTooLarge(RuntimeError):
    """R5: raised before copying starts when a table exceeds `max_rows_per_table` and the policy
    is `fail` (the default)."""

    def __init__(self, table: str, row_count: int, limit: int) -> None:
        self.table = table
        self.row_count = row_count
        self.limit = limit
        super().__init__(
            f"{table} has {row_count} rows, over the practice limit of {limit}; "
            "retry with large_table_policy='recent' to copy only the most recent rows"
        )


class TotalRowLimitExceeded(RuntimeError):
    def __init__(self, total: int, limit: int) -> None:
        self.total = total
        self.limit = limit
        super().__init__(f"the practice copy would need {total} rows, over the total limit {limit}")


@dataclass(frozen=True)
class PracticeOptions:
    max_rows_per_table: int
    max_rows_total: int
    large_table_policy: LargeTablePolicy = "fail"


@dataclass(frozen=True)
class TableCopyStat:
    table: str
    row_count: int
    subset: bool = False


@dataclass(frozen=True)
class PracticeCopy:
    run_id: str
    database_name: str
    tables: tuple[str, ...]
    table_stats: tuple[TableCopyStat, ...]
    warnings: tuple[DdlWarning, ...]

    @property
    def total_rows(self) -> int:
        return sum(s.row_count for s in self.table_stats)


def scratch_db_name(run_id: str) -> str:
    """R10: `dp_practice_<run_id lowercase>`, deterministic so re-running the same run's prepare
    step (after a worker crash, AC9) is an idempotent operation, never a duplicate."""
    raw = run_id.split("_", 1)[-1].lower()
    return f"dp_practice_{raw}"


def build_scratch_connector(admin_url: str, run_id: str) -> PostgresConnector:
    """Shared by `create_copy` (right after the database is created) and
    `core/engine/runner.py` (for every later step of the same practice run, which needs no other
    state than the run id to rebuild the identical connector, R10)."""
    admin_info = admin.parse_admin_url(admin_url)
    scratch_info = admin.scratch_conn_info(admin_info, dbname=scratch_db_name(run_id))
    config = PostgresConnectionConfig(
        connection_id=f"practice:{run_id}",
        host=scratch_info.host,
        port=scratch_info.port,
        dbname=scratch_info.maintenance_db,
        ssl_mode=scratch_info.sslmode,
        read_user=scratch_info.user,
        read_password=scratch_info.password,
        write_user=scratch_info.user,
        write_password=scratch_info.password,
    )
    return PostgresConnector(config)


def _recent_order_column(table: TableSnapshot) -> str | None:
    names = {c.name for c in table.columns}
    for candidate in _RECENT_CANDIDATE_COLUMNS:
        if candidate in names:
            return candidate
    return None


def _order_column(table: TableSnapshot, *, subset: bool) -> tuple[str, bool]:
    """Returns `(column, descending)`. `recent` orders by the candidate timestamp column (newest
    first) when one exists, else by the primary key descending (R5)."""
    if subset:
        timestamp_col = _recent_order_column(table)
        if timestamp_col is not None:
            return timestamp_col, True
    if table.primary_key is not None and table.primary_key.columns:
        return table.primary_key.columns[0], subset
    return table.columns[0].name, subset


def _build_select_sql(table: TableSnapshot, *, limit: int, subset: bool) -> str:
    columns = ", ".join(quote_ident(c.name) for c in table.columns)
    order_col, descending = _order_column(table, subset=subset)
    direction = "DESC" if descending else "ASC"
    return (
        f"SELECT {columns} FROM {quote_ident(table.qualified_name)} "
        f"ORDER BY {quote_ident(order_col)} {direction} LIMIT {limit}"
    )


async def _count_rows(conn: Any, table: TableSnapshot) -> int:
    async with conn.cursor() as cur:
        await cur.execute(f"SELECT count(*) FROM {quote_ident(table.qualified_name)}")
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def create_copy(
    *,
    source_connector: PostgresConnector,
    snapshot: SchemaSnapshot,
    sql_statements: list[str],
    confirmed_rules: list[ConfirmedRule],
    max_tables: int,
    options: PracticeOptions,
    run_id: str,
    admin_url: str,
) -> PracticeCopy:
    """R2-R5/R9: selects the tables (R3), copies them from `source_connector` (read login only)
    into a fresh scratch database. Raises `TableLimitExceeded`/`TableTooLarge`/
    `TotalRowLimitExceeded` before copying any data if the limits would be exceeded."""
    selection = select_tables(
        sql_statements=sql_statements,
        snapshot=snapshot,
        confirmed_rules=confirmed_rules,
        max_tables=max_tables,
    )
    tables = list(selection.tables)

    admin_info = admin.parse_admin_url(admin_url)
    db_name = scratch_db_name(run_id)
    # R10/AC9: deterministic name, idempotent creation. A retried `_practice_prepare` attempt
    # (worker crash mid-copy) always starts the scratch database fresh rather than appending to a
    # half-populated one: drop-then-create, never bare `CREATE DATABASE` on top of an existing one.
    await admin.drop_database(admin_info, db_name)
    await admin.create_database(admin_info, db_name)
    scratch_connector = build_scratch_connector(admin_url, run_id)

    ddl = generate_ddl(snapshot, tables)
    async with scratch_connector.connect("write") as sconn:
        async with sconn.cursor() as cur:
            for statement in ddl.create_statements:
                await cur.execute(statement)
        await sconn.commit()

    by_name = {t.qualified_name: t for t in snapshot.tables}
    stats: list[TableCopyStat] = []
    subset_tables: set[str] = set()
    total_rows = 0
    warnings = list(ddl.warnings)

    async with source_connector.connect("read") as source_conn:
        async with scratch_connector.connect("write") as dest_conn:
            for table_name in ddl.copied_tables:
                table = by_name[table_name]
                row_count = await _count_rows(source_conn, table)
                subset = False
                limit = options.max_rows_per_table
                if row_count > limit:
                    if options.large_table_policy == "fail":
                        raise TableTooLarge(table_name, row_count, limit)
                    subset = True
                    subset_tables.add(table_name)
                    warnings.append(
                        DdlWarning(
                            kind="not_copied",
                            table=table_name,
                            detail=(
                                f"{table_name} has {row_count} rows, over the per-table limit "
                                f"of {limit}; copied only the most recent {limit}"
                            ),
                        )
                    )
                copy_count = min(row_count, limit)
                total_rows += copy_count
                if total_rows > options.max_rows_total:
                    raise TotalRowLimitExceeded(total_rows, options.max_rows_total)

                select_sql = _build_select_sql(table, limit=limit, subset=subset)
                columns = tuple(c.name for c in table.columns)
                written = await copy_table(
                    source_conn=source_conn,
                    dest_conn=dest_conn,
                    select_sql=select_sql,
                    dest_table=quote_ident(table_name),
                    columns=columns,
                )
                stats.append(TableCopyStat(table=table_name, row_count=written, subset=subset))

        async with scratch_connector.connect("write") as sconn:
            async with sconn.cursor() as cur:
                for statement in ddl.fk_statements:
                    # R5: a subset table's foreign keys are not created (rows outside the copy
                    # would violate them); matched by the quoted source-table prefix
                    # `generate_ddl` always writes each ALTER TABLE statement with.
                    if any(
                        statement.startswith(f"ALTER TABLE {quote_ident(t)} ")
                        for t in subset_tables
                    ):
                        continue
                    await cur.execute(statement)
                for table_name in ddl.copied_tables:
                    table = by_name[table_name]
                    for column in table.columns:
                        if column.is_identity or (
                            column.default_expr and "nextval(" in (column.default_expr or "")
                        ):
                            await cur.execute(
                                f"SELECT setval(pg_get_serial_sequence(%s, %s), "
                                f"COALESCE((SELECT max({quote_ident(column.name)}) FROM "
                                f"{quote_ident(table_name)}), 1), "
                                f"(SELECT max({quote_ident(column.name)}) FROM "
                                f"{quote_ident(table_name)}) IS NOT NULL)",
                                (table_name, column.name),
                            )
            await sconn.commit()

    return PracticeCopy(
        run_id=run_id,
        database_name=db_name,
        tables=tuple(ddl.copied_tables),
        table_stats=tuple(stats),
        warnings=tuple(warnings),
    )


async def destroy_by_run_id(admin_url: str, run_id: str) -> None:
    """R6/R10: idempotent; safe to call more than once (the run-finished hook, cancellation and
    the reaper may all reach the same run)."""
    admin_info = admin.parse_admin_url(admin_url)
    await admin.drop_database(admin_info, scratch_db_name(run_id))


async def list_scratch_databases(admin_url: str) -> list[str]:
    admin_info = admin.parse_admin_url(admin_url)
    rows = await admin.list_databases(admin_info, prefix="dp_practice_")
    return [name for name, _ in rows]


__all__ = [
    "PracticeOptions",
    "PracticeCopy",
    "TableCopyStat",
    "TableTooLarge",
    "TotalRowLimitExceeded",
    "TableLimitExceeded",
    "scratch_db_name",
    "build_scratch_connector",
    "create_copy",
    "destroy_by_run_id",
    "list_scratch_databases",
]
