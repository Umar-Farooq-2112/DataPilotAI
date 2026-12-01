"""Unit tests for `core/builder/sql_check.py` (SPEC-011): a real, table-scoped `SqlChecker` built
from a `SchemaSnapshot`, used by `core/builder/nodes.py` so a generated spec can never reference a
table the connection cannot see (AC7/AC8)."""

import asyncio
from collections.abc import Coroutine
from typing import Any

from core.builder.sql_check import SnapshotSqlChecker
from core.connectors.base import ColumnSnapshot, PrimaryKeySnapshot, SchemaSnapshot, TableSnapshot


def _column(name: str) -> ColumnSnapshot:
    return ColumnSnapshot(
        name=name,
        data_type="text",
        nullable=True,
        has_default=False,
        is_identity=False,
        is_generated=False,
    )


def _snapshot() -> SchemaSnapshot:
    orders = TableSnapshot(
        schema_name="public",
        name="orders",
        kind="table",
        columns=(_column("id"), _column("status")),
        primary_key=PrimaryKeySnapshot(name="orders_pkey", columns=("id",)),
    )
    return SchemaSnapshot(schemas=("public",), tables=(orders,))


def _run(coro: Coroutine[Any, Any, Any]) -> Any:
    return asyncio.run(coro)


def test_select_from_allowed_table_passes() -> None:
    checker = SnapshotSqlChecker(_snapshot())
    result = _run(checker.check("SELECT id FROM public.orders", allowed_kinds=("select",)))
    assert result.ok


def test_select_from_unknown_table_is_rejected() -> None:
    checker = SnapshotSqlChecker(_snapshot())
    result = _run(
        checker.check("SELECT id FROM public.does_not_exist", allowed_kinds=("select",))
    )
    assert not result.ok


def test_update_with_where_on_writable_table_passes() -> None:
    checker = SnapshotSqlChecker(_snapshot())
    result = _run(
        checker.check(
            "UPDATE public.orders SET status = :s WHERE id = :id",
            allowed_kinds=("update", "insert"),
        )
    )
    assert result.ok


def test_update_on_unknown_table_is_rejected() -> None:
    checker = SnapshotSqlChecker(_snapshot())
    result = _run(
        checker.check(
            "UPDATE public.ghost SET status = :s WHERE id = :id",
            allowed_kinds=("update", "insert"),
        )
    )
    assert not result.ok


def test_delete_is_rejected() -> None:
    checker = SnapshotSqlChecker(_snapshot())
    result = _run(checker.check("DELETE FROM public.orders", allowed_kinds=("select",)))
    assert not result.ok
