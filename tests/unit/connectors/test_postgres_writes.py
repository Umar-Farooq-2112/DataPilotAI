"""Pure write-path helpers (SPEC-009 R3/R6): diffing and key-set hashing."""

from __future__ import annotations

import pytest

from core.connectors.base import UndoUnsafeWrite, ValidatedWriteSQL
from core.connectors.postgres.connector import _build_preview
from core.connectors.postgres.writes import (
    compute_key_set_hash,
    diff_row,
    pk_value,
    write_fingerprint,
)


def test_diff_row_reports_only_changed_columns() -> None:
    diff = diff_row(
        {"id": 1},
        {"id": 1, "status": "new", "amount": 10},
        {"id": 1, "status": "shipped", "amount": 10},
    )
    assert diff.changed_columns == ("status",)


def test_diff_row_insert_has_no_before_and_no_changed_columns() -> None:
    diff = diff_row({"id": 1}, None, {"id": 1, "status": "new"})
    assert diff.before is None
    assert diff.changed_columns == ()


def test_key_set_hash_is_order_independent() -> None:
    a = compute_key_set_hash([{"id": 1}, {"id": 2}])
    b = compute_key_set_hash([{"id": 2}, {"id": 1}])
    assert a == b


def test_key_set_hash_changes_when_the_set_changes() -> None:
    a = compute_key_set_hash([{"id": 1}, {"id": 2}])
    b = compute_key_set_hash([{"id": 1}, {"id": 3}])
    assert a != b


def test_pk_value_extracts_only_pk_columns() -> None:
    row = {"order_id": 1, "line_no": 2, "qty": 5}
    assert pk_value(row, ("order_id", "line_no")) == {"order_id": 1, "line_no": 2}


def _ins(cols: tuple[str, ...]) -> ValidatedWriteSQL:
    return ValidatedWriteSQL(
        normalized_sql="INSERT ...",
        statement_kind="insert",
        table="public.t",
        pk_columns=("id",),
        params={},
        insert_columns=cols,
    )


def test_insert_fingerprint_ignores_generated_key_and_defaults() -> None:
    a = write_fingerprint(_ins(("name",)), [{"id": 7, "name": "x", "created_at": "t1"}])
    b = write_fingerprint(_ins(("name",)), [{"id": 8, "name": "x", "created_at": "t2"}])
    assert a == b


def test_insert_fingerprint_changes_when_named_values_change() -> None:
    a = write_fingerprint(_ins(("name",)), [{"id": 7, "name": "x"}])
    b = write_fingerprint(_ins(("name",)), [{"id": 7, "name": "y"}])
    assert a != b


def test_update_and_delete_fingerprint_is_the_primary_key_set() -> None:
    v = ValidatedWriteSQL(
        normalized_sql="DELETE ...",
        statement_kind="delete",
        table="public.t",
        pk_columns=("id",),
        params={},
    )
    assert write_fingerprint(v, [{"id": 1, "x": 1}]) == compute_key_set_hash([{"id": 1}])


def test_update_row_without_a_before_image_fails_closed() -> None:
    # A row the UPDATE returned but the before-SELECT did not see (e.g. inserted concurrently)
    # must never be recorded as an insert: undo would delete a row that existed before.
    v = ValidatedWriteSQL(
        normalized_sql="UPDATE ...",
        statement_kind="update",
        table="public.t",
        pk_columns=("id",),
        params={},
    )
    with pytest.raises(UndoUnsafeWrite):
        _build_preview(v, {}, [{"id": 1, "x": 2}], 10)
