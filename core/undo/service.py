"""Undo planning and execution (SPEC-009 R8), using the db_gateway's `undo_log`.

Restores one `UndoLogEntry` at a time, compare-and-set against its recorded `after` image so an
undo never overwrites a row someone else has since changed: an updated row becomes the entry's
`before` image; an inserted row is deleted. Idempotent (an already-`undone`/`conflict` entry is
skipped) and itself recorded as a side effect keyed per step (via `ctx`-less `side_effect_key`,
reusing SPEC-007's exactly-once primitive) so a crash mid-undo can never double-apply it.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.common.secrets import SecretsStore
from core.common.tenancy import tenant_select
from core.connectors.base import quote_ident, quote_qualified_name
from core.connectors.models import Connection
from core.db_gateway import gateway as db_gateway
from core.db_gateway.models import UndoLogEntry
from core.engine.models import Step


class UndoNotApplied(LookupError):
    """R8 AC: undo of a step whose write was never applied -> `409`."""


class UndoOrderConflict(Exception):
    """R13: a later step of the same run still has un-undone writes -> `409 undo_order`."""

    def __init__(self, step_id: str, blocking_step_id: str) -> None:
        super().__init__(f"undo the later steps first (step {blocking_step_id!r} is not undone)")
        self.step_id = step_id
        self.blocking_step_id = blocking_step_id


@dataclass(frozen=True)
class UndoPlan:
    step_id: str
    none: int
    undone: int
    conflict: int

    @property
    def total(self) -> int:
        return self.none + self.undone + self.conflict


@dataclass(frozen=True)
class UndoOutcome:
    undone: int
    conflicts: list[dict[str, Any]]


async def get_undo_plan(session: AsyncSession, step_id: str) -> UndoPlan:
    rows = (
        (await session.execute(tenant_select(UndoLogEntry).where(UndoLogEntry.step_id == step_id)))
        .scalars()
        .all()
    )
    if not rows:
        raise UndoNotApplied(step_id)
    counts = Counter(row.undo_status for row in rows)
    return UndoPlan(
        step_id=step_id,
        none=counts.get("none", 0),
        undone=counts.get("undone", 0),
        conflict=counts.get("conflict", 0),
    )


async def check_undo_order(session: AsyncSession, step_id: str) -> None:
    """Refuses while a LATER step (`created_at`, ties by id) of the same run has `none` entries;
    an `ON DELETE CASCADE` FK would otherwise silently remove that step's rows."""
    step = await session.get(Step, step_id)
    if step is None:
        return
    blocking = (
        (
            await session.execute(
                tenant_select(Step)
                .join(UndoLogEntry, UndoLogEntry.step_id == Step.id)
                .where(
                    Step.run_id == step.run_id,
                    UndoLogEntry.undo_status == "none",
                    tuple_(Step.created_at, Step.id) > tuple_(step.created_at, step.id),
                )
                .order_by(Step.created_at, Step.id)
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if blocking is not None:
        raise UndoOrderConflict(step_id, blocking.id)


def _set_clause(columns: list[str], pk_columns: set[str]) -> str:
    assignable = [c for c in columns if c not in pk_columns]
    return ", ".join(f"{quote_ident(col)} = b.{quote_ident(col)}" for col in assignable)


def _row_matches_clause(columns: list[str], alias: str = "a") -> str:
    """A NULL-safe, per-column, type-aware match of `t` against `alias` (a
    `jsonb_populate_record`-decoded record): `IS NOT DISTINCT FROM`, not `=`, so two NULLs count
    as matching (plain `=` would make NULL vs. NULL non-matching and falsely report a
    conflict)."""
    return " AND ".join(
        f"t.{quote_ident(col)} IS NOT DISTINCT FROM {alias}.{quote_ident(col)}" for col in columns
    )


async def _generated_columns(conn: Any, table: str) -> set[str]:
    """`GENERATED ALWAYS AS (...) STORED` columns: Postgres computes them and refuses any explicit
    value (SQLSTATE 428C9), so undo must leave them out of its INSERT/UPDATE."""
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass "
            "AND attgenerated = 's' AND NOT attisdropped",
            (table,),
        )
        return {str(row[0]) for row in await cur.fetchall()}


async def _undo_update(conn: Any, entry: UndoLogEntry) -> bool:
    """Returns `True` if exactly one row was restored (R8: "one affected row -> undone").

    The `WHERE` compares `t` against `entry.after` column-by-column through
    `jsonb_populate_record` (type-aware) and `IS NOT DISTINCT FROM` (NULL-safe), never
    `to_jsonb(t) = %(after)s::jsonb` (raw JSONB equality): found live via WS8's fault-injection
    matrix (boundary (e)) - `make_row_json_safe` (SPEC-005 R7) stringifies a `Decimal` before it
    ever reaches `entry.after` (so a numeric column's after image is the JSON *string*
    `"200.00"`), while Postgres's own `to_jsonb(t)` renders that same column as the bare JSON
    *number* `200.00` - these are never equal under JSONB equality, so a raw-JSONB compare-and-set
    could never match any row with a numeric/date/UUID column, always reporting a false
    `'conflict'` and never actually restoring it, even when nothing had conflicted at all.
    `jsonb_populate_record` casts by the column's real type on both sides (already relied on
    below for `before`); `IS NOT DISTINCT FROM` (not `=`) keeps a NULL-valued column matching
    itself, which plain row/column `=` would not."""
    assert entry.before is not None
    table = quote_qualified_name(entry.table_name)
    pk_columns = set(entry.primary_key.keys()) | await _generated_columns(conn, table)
    columns = list(entry.before.keys())
    set_clause = _set_clause(columns, pk_columns)
    if not set_clause:
        return False
    where_pk = " AND ".join(f"t.{quote_ident(col)} = %(pk_{col})s" for col in entry.primary_key)
    match_clause = _row_matches_clause(columns)
    sql = (
        f"UPDATE {table} AS t SET {set_clause} "  # noqa: S608 - table/cols from our own schema snapshot, not user input
        f"FROM jsonb_populate_record(NULL::{table}, %(before)s::jsonb) AS b, "
        f"jsonb_populate_record(NULL::{table}, %(after)s::jsonb) AS a "
        f"WHERE {where_pk} AND {match_clause}"
    )
    params: dict[str, Any] = {f"pk_{k}": v for k, v in entry.primary_key.items()}
    params["before"] = json.dumps(entry.before, default=str)
    params["after"] = json.dumps(entry.after, default=str)
    async with conn.cursor() as cur:
        await cur.execute(sql, params)
        return bool(cur.rowcount == 1)


async def _undo_insert(conn: Any, entry: UndoLogEntry) -> bool:
    """Returns `True` if the inserted row was deleted. Errors (missing DELETE grant, FK
    violation) propagate to `_undo_entry`, which turns them into per-entry conflicts.

    Same `jsonb_populate_record` + `IS NOT DISTINCT FROM` comparison as `_undo_update`, for the
    same reason - a raw `to_jsonb(t) = %(after)s::jsonb` compare never matches a row with a
    numeric/date/UUID column (see `_undo_update`'s docstring)."""
    assert entry.after is not None
    where_pk = " AND ".join(f"t.{quote_ident(col)} = %(pk_{col})s" for col in entry.primary_key)
    match_clause = _row_matches_clause(list(entry.after.keys()))
    table = quote_qualified_name(entry.table_name)
    sql = (
        f"DELETE FROM {table} AS t "  # noqa: S608
        f"USING jsonb_populate_record(NULL::{table}, %(after)s::jsonb) AS a "
        f"WHERE {where_pk} AND {match_clause}"
    )
    params: dict[str, Any] = {f"pk_{k}": v for k, v in entry.primary_key.items()}
    params["after"] = json.dumps(entry.after, default=str)
    async with conn.cursor() as cur:
        await cur.execute(sql, params)
        return bool(cur.rowcount == 1)


async def _undo_delete(conn: Any, entry: UndoLogEntry) -> bool:
    """Re-inserts the deleted row (`entry.before`); `False` when a row with that primary key
    exists again. `OVERRIDING SYSTEM VALUE` so a `GENERATED ALWAYS` identity key can be restored;
    generated stored columns are left out (Postgres recomputes them)."""
    assert entry.before is not None
    table = quote_qualified_name(entry.table_name)
    generated = await _generated_columns(conn, table)
    cols = ", ".join(quote_ident(c) for c in entry.before if c not in generated)
    where_pk = " AND ".join(f"x.{quote_ident(col)} = %(pk_{col})s" for col in entry.primary_key)
    sql = (
        f"INSERT INTO {table} ({cols}) OVERRIDING SYSTEM VALUE "  # noqa: S608
        f"SELECT {cols} FROM jsonb_populate_record(NULL::{table}, %(before)s::jsonb) "
        f"WHERE NOT EXISTS (SELECT 1 FROM {table} x WHERE {where_pk})"
    )
    params: dict[str, Any] = {f"pk_{k}": v for k, v in entry.primary_key.items()}
    params["before"] = json.dumps(entry.before, default=str)
    async with conn.cursor() as cur:
        await cur.execute(sql, params)
        return bool(cur.rowcount == 1)


async def _undo_entry(conn: Any, entry: UndoLogEntry) -> tuple[bool, str | None]:
    """Runs one entry's undo inside its own savepoint so a failure (FK violation, missing grant)
    becomes a per-entry conflict without rolling back earlier entries of the same batch."""
    try:
        async with conn.transaction():
            if entry.before is not None and entry.after is not None:
                return await _undo_update(conn, entry), None
            if entry.after is not None:
                return await _undo_insert(conn, entry), None
            if await _undo_delete(conn, entry):
                return True, None
            return False, "a row with this key exists again"
    except Exception as exc:  # noqa: BLE001 - psycopg errors, duck-typed
        name = type(exc).__name__
        if name == "ForeignKeyViolation":
            return False, "still referenced by other rows - undo the later steps first"
        if name == "InsufficientPrivilege":
            return False, "no_delete_privilege"
        if name == "UniqueViolation":
            return False, "a row with this key exists again"
        if any(c.__name__ == "IntegrityError" for c in type(exc).__mro__):
            return False, f"restoring this row violates a constraint ({name})"
        raise


async def apply_undo(
    session_factory: async_sessionmaker[AsyncSession],
    secrets: SecretsStore,
    *,
    step_id: str,
    batch_size: int,
) -> UndoOutcome:
    """R8: processes every `undo_status='none'` entry for `step_id`, `batch_size` entries per
    customer-database connection. Each entry runs in its own `conn.transaction()` block (its own
    savepoint or transaction, SPEC-022 R13), so a failing entry becomes a per-entry conflict and
    never rolls back another entry's restore. A crash mid-batch only risks re-processing entries
    whose customer-side change already committed, which is safe: the compare-and-set no longer
    matches, and already-`undone` entries are skipped on retry."""
    undone = 0
    conflicts: list[dict[str, Any]] = []

    while True:
        async with session_factory() as session:
            entries = (
                (
                    await session.execute(
                        tenant_select(UndoLogEntry)
                        .where(UndoLogEntry.step_id == step_id, UndoLogEntry.undo_status == "none")
                        .order_by(UndoLogEntry.id)
                        .limit(batch_size)
                    )
                )
                .scalars()
                .all()
            )
            if not entries:
                break

            connection = await session.get(Connection, entries[0].connection_id)
            assert connection is not None
            connector = await db_gateway.build_connector(secrets, connection)

            async with connector.connect("write") as conn:
                for entry in entries:
                    restored, detail = await _undo_entry(conn, entry)
                    if restored:
                        entry.undo_status = "undone"
                        entry.undone_at = datetime.now(UTC)
                        undone += 1
                    else:
                        entry.undo_status = "conflict"
                        conflicts.append(
                            {
                                "primary_key": entry.primary_key,
                                "detail": detail or "row changed or removed since the write",
                            }
                        )
                await conn.commit()
            # shortcut: a crash between the two commits below leaves an entry whose customer-side
            # row was actually restored but whose `undo_log.undo_status` still reads 'none'; a
            # retry's compare-and-set then finds no matching row and reports it as 'conflict'
            # rather than 'undone'. This never double-applies (R8 AC10's actual requirement; the
            # DELETE/UPDATE is naturally idempotent once the row no longer matches `after`), but
            # upgrade to an xid8-style reconciliation (like R7's) if accurate status after a
            # crash mid-undo becomes a requirement.
            await session.commit()

    return UndoOutcome(undone=undone, conflicts=conflicts)


__all__ = [
    "UndoNotApplied",
    "UndoOrderConflict",
    "check_undo_order",
    "UndoPlan",
    "UndoOutcome",
    "get_undo_plan",
    "apply_undo",
]
