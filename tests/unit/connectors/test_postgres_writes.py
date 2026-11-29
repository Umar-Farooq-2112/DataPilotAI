"""Pure write-path helpers (SPEC-009 R3/R6): diffing and key-set hashing."""

from __future__ import annotations

from core.connectors.postgres.writes import compute_key_set_hash, diff_row, pk_value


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
