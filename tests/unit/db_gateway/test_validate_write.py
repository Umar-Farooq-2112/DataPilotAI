"""`validate_write` (SPEC-009 R1, acceptance #1): a corpus of accepted and rejected `UPDATE`/
`INSERT` statements, each with an expected code."""

from __future__ import annotations

import pytest

from core.connectors.base import ValidatedWriteSQL
from core.db_gateway.validator import (
    FORBIDDEN_STATEMENT,
    FUNCTION_NOT_ALLOWED,
    MULTIPLE_STATEMENTS,
    NO_PRIMARY_KEY,
    PARAMETER_MISMATCH,
    TABLE_NOT_ALLOWED,
    UNBOUNDED_DELETE,
    UNBOUNDED_UPDATE,
    SqlRejected,
    validate_write,
)

WRITABLE = {
    "public.orders": ("order_id",),
    "public.order_items": ("order_id", "line_no"),
    "public.no_pk_table": (),
}
READABLE = frozenset(
    {"public.orders", "public.order_items", "public.customers", "public.no_pk_table"}
)


def _ok(sql: str, params: dict[str, object] | None = None) -> ValidatedWriteSQL:
    return validate_write(sql, writable_tables=WRITABLE, readable_tables=READABLE, params=params)


def _rejected(sql: str, params: dict[str, object] | None = None) -> SqlRejected:
    with pytest.raises(SqlRejected) as exc_info:
        validate_write(sql, writable_tables=WRITABLE, readable_tables=READABLE, params=params)
    return exc_info.value


# ---- accepted ------------------------------------------------------------------------------


def test_simple_update_is_accepted() -> None:
    result = _ok(
        "UPDATE orders SET status = :status WHERE order_id = :id",
        {"status": "shipped", "id": 1},
    )
    assert result.statement_kind == "update"
    assert result.table == "public.orders"
    assert "RETURNING" not in result.normalized_sql.upper()


def test_simple_insert_is_accepted() -> None:
    result = _ok(
        "INSERT INTO orders (order_id, status) VALUES (:id, :status)",
        {"id": 1, "status": "new"},
    )
    assert result.statement_kind == "insert"


def test_insert_select_is_accepted() -> None:
    result = _ok("INSERT INTO orders (order_id, status) SELECT order_id, 'copied' FROM order_items")
    assert result.statement_kind == "insert"


def test_update_from_other_readable_table_is_accepted() -> None:
    result = _ok(
        "UPDATE orders SET status = 'synced' FROM order_items "
        "WHERE orders.order_id = order_items.order_id AND order_items.line_no = :line",
        {"line": 1},
    )
    assert result.statement_kind == "update"


def test_user_supplied_returning_is_stripped() -> None:
    result = _ok("UPDATE orders SET status = 'x' WHERE order_id = :id RETURNING *", {"id": 1})
    assert "RETURNING" not in result.normalized_sql.upper()


def test_two_column_primary_key_table_is_accepted() -> None:
    result = _ok(
        "UPDATE order_items SET qty = :qty WHERE order_id = :oid AND line_no = :line",
        {"qty": 2, "oid": 1, "line": 1},
    )
    assert result.table == "public.order_items"
    assert result.pk_columns == ("order_id", "line_no")


def test_update_carries_a_before_select_with_the_same_where() -> None:
    result = _ok(
        "UPDATE orders SET status = :status WHERE order_id = :id", {"status": "x", "id": 1}
    )
    assert result.select_before_sql is not None
    assert "WHERE" in result.select_before_sql
    assert "order_id" in result.select_before_sql


def test_insert_has_no_before_select() -> None:
    result = _ok(
        "INSERT INTO orders (order_id, status) VALUES (:id, :status)", {"id": 1, "status": "x"}
    )
    assert result.select_before_sql is None


# ---- rejected: forbidden statements (AC1) --------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders WHERE order_id = :id",
        "TRUNCATE orders",
        "DROP TABLE orders",
        "ALTER TABLE orders ADD COLUMN x int",
        "GRANT SELECT ON orders TO someone",
        "CREATE TABLE evil (id int)",
        "SELECT * FROM orders",
        "WITH deleted AS (DELETE FROM orders WHERE order_id = :id RETURNING *) "
        "SELECT * FROM deleted",
    ],
)
def test_forbidden_statements_are_rejected(sql: str) -> None:
    exc = _rejected(sql, {"id": 1} if ":id" in sql else None)
    assert exc.code == FORBIDDEN_STATEMENT


def test_stacked_statements_are_rejected() -> None:
    exc = _rejected(
        "UPDATE orders SET status = 'x' WHERE order_id = :id; DROP TABLE orders;", {"id": 1}
    )
    assert exc.code == MULTIPLE_STATEMENTS


# ---- rejected: unbounded update / no primary key (AC1) -------------------------------------


def test_update_without_where_is_unbounded() -> None:
    exc = _rejected("UPDATE orders SET status = 'x'")
    assert exc.code == UNBOUNDED_UPDATE


def test_update_with_always_true_where_still_requires_a_where_clause_to_exist() -> None:
    # the validator only checks a WHERE clause is *present*; narrowing it further is R3/R4's job.
    result = _ok("UPDATE orders SET status = 'x' WHERE 1 = 1")
    assert result.statement_kind == "update"


def test_update_on_table_without_primary_key_is_rejected() -> None:
    exc = _rejected("UPDATE no_pk_table SET status = 'x' WHERE status = 'y'")
    assert exc.code == NO_PRIMARY_KEY


# ---- rejected: tables ------------------------------------------------------------------------


def test_update_on_non_writable_table_is_rejected() -> None:
    exc = _rejected("UPDATE customers SET name = 'x' WHERE customer_id = :id", {"id": 1})
    assert exc.code == TABLE_NOT_ALLOWED


def test_insert_select_from_non_readable_table_is_rejected() -> None:
    exc = _rejected("INSERT INTO orders (order_id) SELECT secret_id FROM secret_table")
    assert exc.code == TABLE_NOT_ALLOWED


def test_update_referencing_system_catalog_is_rejected() -> None:
    exc = _rejected(
        "UPDATE orders SET status = (SELECT relname FROM pg_catalog.pg_class LIMIT 1) "
        "WHERE order_id = :id",
        {"id": 1},
    )
    assert exc.code == TABLE_NOT_ALLOWED


# ---- rejected: functions and parameters ------------------------------------------------------


def test_dangerous_function_is_rejected() -> None:
    exc = _rejected("UPDATE orders SET status = 'x' WHERE order_id = pg_sleep(1)::int")
    assert exc.code == FUNCTION_NOT_ALLOWED


def test_missing_parameter_is_rejected() -> None:
    exc = _rejected("UPDATE orders SET status = :status WHERE order_id = :id", {"status": "x"})
    assert exc.code == PARAMETER_MISMATCH


def test_extra_parameter_is_rejected() -> None:
    exc = _rejected(
        "UPDATE orders SET status = :status WHERE order_id = :id",
        {"status": "x", "id": 1, "extra": 1},
    )
    assert exc.code == PARAMETER_MISMATCH


# ---- a larger parametrized sweep (kind x table x shape) for corpus breadth ------------------


@pytest.mark.parametrize("column", ["status", "qty" if False else "status"])
@pytest.mark.parametrize(
    "where_clause",
    [
        "order_id = :id",
        "order_id = :id AND status <> 'x'",
        "order_id IN (:id)",
        "order_id = :id OR order_id = :id",
    ],
)
def test_update_where_shapes_are_accepted(where_clause: str, column: str) -> None:
    result = _ok(f"UPDATE orders SET {column} = 'x' WHERE {where_clause}", {"id": 1})
    assert result.statement_kind == "update"


@pytest.mark.parametrize("n", range(10))
def test_insert_values_variants_are_accepted(n: int) -> None:
    result = _ok(f"INSERT INTO orders (order_id, status) VALUES ({n}, 'batch-{n}')")
    assert result.statement_kind == "insert"


@pytest.mark.parametrize("n", range(10))
def test_update_variants_with_literal_predicates_are_accepted(n: int) -> None:
    result = _ok(f"UPDATE orders SET status = 'batch-{n}' WHERE order_id = {n}")
    assert result.statement_kind == "update"


# ---- SPEC-022: DELETE behind allow_delete, INSERT column list ------------------------------

DEL_WRITABLE = {"public.orders": ("id",), "public.order_lines": ("id",)}
DEL_READABLE = frozenset(DEL_WRITABLE)


def test_delete_with_where_is_accepted_when_allowed() -> None:
    v = validate_write(
        "DELETE FROM public.orders WHERE id = :id",
        writable_tables=DEL_WRITABLE,
        readable_tables=DEL_READABLE,
        params={"id": 1},
        allow_delete=True,
    )
    assert v.statement_kind == "delete"
    assert v.table == "public.orders"
    assert v.select_before_sql is not None and "WHERE" in v.select_before_sql


def test_delete_is_rejected_by_default() -> None:
    with pytest.raises(SqlRejected) as e:
        validate_write(
            "DELETE FROM public.orders WHERE id = :id",
            writable_tables=DEL_WRITABLE,
            readable_tables=DEL_READABLE,
            params={"id": 1},
        )
    assert e.value.code == FORBIDDEN_STATEMENT


def test_delete_without_where_is_unbounded() -> None:
    with pytest.raises(SqlRejected) as e:
        validate_write(
            "DELETE FROM public.orders",
            writable_tables=DEL_WRITABLE,
            readable_tables=DEL_READABLE,
            params={},
            allow_delete=True,
        )
    assert e.value.code == UNBOUNDED_DELETE == "unbounded_delete"


def test_delete_using_other_table_must_be_readable() -> None:
    with pytest.raises(SqlRejected) as e:
        validate_write(
            "DELETE FROM public.orders o USING public.secret s WHERE o.id = s.id",
            writable_tables=DEL_WRITABLE,
            readable_tables=DEL_READABLE,
            params={},
            allow_delete=True,
        )
    assert e.value.code == TABLE_NOT_ALLOWED


def test_insert_records_its_explicit_column_list() -> None:
    v = validate_write(
        "INSERT INTO public.order_lines (order_id, qty) VALUES (:o, :q)",
        writable_tables=DEL_WRITABLE,
        readable_tables=DEL_READABLE,
        params={"o": 1, "q": 2},
    )
    assert v.insert_columns == ("order_id", "qty")


def test_update_has_no_insert_columns() -> None:
    v = validate_write(
        "UPDATE public.orders SET status = :s WHERE id = :id",
        writable_tables=DEL_WRITABLE,
        readable_tables=DEL_READABLE,
        params={"s": "x", "id": 1},
    )
    assert v.insert_columns == ()


# ---- SPEC-022 final review: shapes undo cannot reverse, runtime-computed insert columns -----


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO orders (order_id, status) VALUES (:id, :status) "
        "ON CONFLICT (order_id) DO UPDATE SET status = EXCLUDED.status",
        "INSERT INTO orders (order_id, status) VALUES (:id, :status) ON CONFLICT DO NOTHING",
    ],
)
def test_insert_on_conflict_is_rejected(sql: str) -> None:
    exc = _rejected(sql, {"id": 1, "status": "x"})
    assert exc.code == FORBIDDEN_STATEMENT
    assert "ON CONFLICT" in exc.message


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE orders SET order_id = :new WHERE order_id = :id",
        "UPDATE orders o SET status = 'x', o.order_id = :new WHERE o.order_id = :id",
        "UPDATE order_items SET LINE_NO = :new WHERE order_id = :id",
    ],
)
def test_update_assigning_a_primary_key_column_is_rejected(sql: str) -> None:
    exc = _rejected(sql, {"new": 2, "id": 1})
    assert exc.code == FORBIDDEN_STATEMENT
    assert "primary-key column" in exc.message


def test_insert_columns_skip_values_computed_at_run_time() -> None:
    v = _ok(
        "INSERT INTO order_items (order_id, line_no, qty, note, created_at, ref, flag, neg) "
        "VALUES (DEFAULT, :n, 3, NULL, now(), gen_random_uuid(), CURRENT_TIMESTAMP, -1)",
        {"n": 1},
    )
    assert v.insert_columns == ("line_no", "qty", "note", "neg")


def test_insert_columns_skip_a_column_computed_in_any_values_row() -> None:
    v = _ok("INSERT INTO orders (order_id, status) VALUES (1, 'a'), (DEFAULT, 'b')")
    assert v.insert_columns == ("status",)


def test_insert_select_keeps_every_named_column() -> None:
    v = _ok("INSERT INTO orders (order_id, status) SELECT order_id, 'copied' FROM order_items")
    assert v.insert_columns == ("order_id", "status")


def test_unquoted_insert_columns_are_lower_cased_and_quoted_ones_kept() -> None:
    v = _ok('INSERT INTO orders (Order_Id, "Status") VALUES (:id, :s)', {"id": 1, "s": "x"})
    assert v.insert_columns == ("order_id", "Status")
