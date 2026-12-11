"""Integration tests for per-entry undo (SPEC-022 R3, R13): DELETE restore and savepoint-isolated
conflicts, on a real Postgres via testcontainers, as a non-owner writer role."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from testcontainers.community.postgres import PostgresContainer

from core.db_gateway.models import UndoLogEntry
from core.undo.service import _undo_entry

ADMIN_USER = "dp_admin"
ADMIN_PASSWORD = "admin-pw"
DB_NAME = "testdb"


@pytest.fixture(scope="module")
def container() -> Iterator[PostgresContainer]:
    c = PostgresContainer(
        "postgres:16-alpine", username=ADMIN_USER, password=ADMIN_PASSWORD, dbname=DB_NAME
    )
    c.start()
    try:
        yield c
    finally:
        c.stop()


async def _connect(c: PostgresContainer, user: str, password: str) -> psycopg.AsyncConnection:
    return await psycopg.AsyncConnection.connect(
        host=c.get_container_host_ip(),
        port=int(c.get_exposed_port(5432)),
        dbname=DB_NAME,
        user=user,
        password=password,
    )


@pytest.fixture
async def env(container: PostgresContainer) -> Any:
    """Fresh tables per test; returns (admin, writer) connections."""
    admin = await _connect(container, ADMIN_USER, ADMIN_PASSWORD)
    await admin.set_autocommit(True)
    async with admin.cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS u_child, u_parent, u_gen")
        await cur.execute("CREATE TABLE u_parent (id integer PRIMARY KEY, name text UNIQUE)")
        await cur.execute(
            "CREATE TABLE u_child (id integer PRIMARY KEY, "
            "parent_id integer REFERENCES u_parent(id))"
        )
        await cur.execute(
            "CREATE TABLE u_gen (id integer PRIMARY KEY, qty integer, "
            "double_qty integer GENERATED ALWAYS AS (qty * 2) STORED)"
        )
        await cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'dp_w'")
        if not await cur.fetchone():
            await cur.execute("CREATE ROLE dp_w LOGIN PASSWORD 'w-pw'")
        await cur.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON u_parent, u_child, u_gen TO dp_w"
        )
    writer = await _connect(container, "dp_w", "w-pw")
    try:
        yield admin, writer
    finally:
        await writer.close()
        await admin.close()


def _entry(
    table: str, pk: dict[str, Any], before: dict[str, Any] | None, after: dict[str, Any] | None
) -> UndoLogEntry:
    return UndoLogEntry(
        step_id="stp_x",
        connection_id="conn_x",
        table_name=table,
        primary_key=pk,
        before=before,
        after=after,
        applied_at=datetime.now(UTC),
    )


async def _fetch(conn: psycopg.AsyncConnection, sql: str) -> list[tuple[Any, ...]]:
    async with conn.cursor() as cur:
        await cur.execute(sql)  # type: ignore[arg-type]
        return await cur.fetchall()


async def test_undo_delete_reinserts_the_deleted_row(env: Any) -> None:
    admin, writer = env
    entry = _entry("u_parent", {"id": 1}, {"id": 1, "name": "a"}, None)
    restored, detail = await _undo_entry(writer, entry)
    await writer.commit()
    assert restored and detail is None
    assert await _fetch(admin, "SELECT id, name FROM u_parent") == [(1, "a")]


async def test_undo_delete_is_conflict_when_the_key_exists_again(env: Any) -> None:
    admin, writer = env
    async with admin.cursor() as cur:
        await cur.execute("INSERT INTO u_parent VALUES (1, 'other')")
    entry = _entry("u_parent", {"id": 1}, {"id": 1, "name": "a"}, None)
    restored, detail = await _undo_entry(writer, entry)
    assert not restored and detail == "a row with this key exists again"


async def test_undoing_a_parent_insert_with_a_live_child_is_a_conflict_not_an_error(
    env: Any,
) -> None:
    admin, writer = env
    async with admin.cursor() as cur:
        await cur.execute("INSERT INTO u_parent VALUES (1, 'a')")
        await cur.execute("INSERT INTO u_child VALUES (10, 1)")
    entry = _entry("u_parent", {"id": 1}, None, {"id": 1, "name": "a"})
    restored, detail = await _undo_entry(writer, entry)
    assert not restored
    assert detail == "still referenced by other rows - undo the later steps first"


async def test_a_failed_entry_does_not_roll_back_an_earlier_restored_entry(env: Any) -> None:
    admin, writer = env
    async with admin.cursor() as cur:
        await cur.execute("INSERT INTO u_parent VALUES (1, 'a'), (2, 'b')")
        await cur.execute("INSERT INTO u_child VALUES (10, 2)")
    ok = _entry("u_parent", {"id": 1}, None, {"id": 1, "name": "a"})
    bad = _entry("u_parent", {"id": 2}, None, {"id": 2, "name": "b"})
    assert (await _undo_entry(writer, ok))[0] is True
    assert (await _undo_entry(writer, bad))[0] is False
    await writer.commit()
    assert await _fetch(admin, "SELECT id FROM u_parent ORDER BY id") == [(2,)]


async def test_unique_value_reused_is_a_conflict_and_earlier_restore_persists(env: Any) -> None:
    admin, writer = env
    async with admin.cursor() as cur:
        await cur.execute("INSERT INTO u_parent VALUES (5, 'taken')")
    ok = _entry("u_parent", {"id": 1}, {"id": 1, "name": "a"}, None)
    bad = _entry("u_parent", {"id": 2}, {"id": 2, "name": "taken"}, None)
    assert (await _undo_entry(writer, ok))[0] is True
    assert await _undo_entry(writer, bad) == (False, "a row with this key exists again")
    await writer.commit()
    assert await _fetch(admin, "SELECT id FROM u_parent ORDER BY id") == [(1,), (5,)]


async def test_undo_delete_restores_a_row_with_a_generated_column(env: Any) -> None:
    admin, writer = env
    entry = _entry("u_gen", {"id": 1}, {"id": 1, "qty": 3, "double_qty": 6}, None)
    assert await _undo_entry(writer, entry) == (True, None)
    await writer.commit()
    assert await _fetch(admin, "SELECT id, qty, double_qty FROM u_gen") == [(1, 3, 6)]


async def test_undo_update_restores_a_row_with_a_generated_column(env: Any) -> None:
    admin, writer = env
    async with admin.cursor() as cur:
        await cur.execute("INSERT INTO u_gen (id, qty) VALUES (1, 5)")
    entry = _entry(
        "u_gen",
        {"id": 1},
        {"id": 1, "qty": 3, "double_qty": 6},
        {"id": 1, "qty": 5, "double_qty": 10},
    )
    assert await _undo_entry(writer, entry) == (True, None)
    await writer.commit()
    assert await _fetch(admin, "SELECT id, qty, double_qty FROM u_gen") == [(1, 3, 6)]
