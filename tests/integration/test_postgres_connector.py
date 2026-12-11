"""Integration tests for the Postgres connector (SPEC-005 R4, R5, R7, R8): a real Postgres via
testcontainers, `dp_reader`/`dp_writer`-style roles, and a small schema with a primary key,
foreign key, unique constraint, check constraint, index and enum type.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator

import psycopg
import pytest
from testcontainers.community.postgres import PostgresContainer

from core.common.settings import get_settings
from core.connectors.base import (
    Limits,
    QueryTimeout,
    QueryTooExpensive,
    ValidatedSQL,
    ValidatedWriteSQL,
    WriteConflict,
)
from core.connectors.postgres import checks as checks_mod
from core.connectors.postgres.connector import PostgresConnectionConfig, PostgresConnector
from core.connectors.postgres.pool import PoolRegistry
from core.db_gateway.validator import validate_sql, validate_write
from tests.conftest import DEFAULT_ENV

ADMIN_USER = "dp_admin"
ADMIN_PASSWORD = "admin-pw"
DB_NAME = "testdb"


@pytest.fixture(scope="module")
def postgres_container() -> Iterator[PostgresContainer]:
    container = PostgresContainer(
        "postgres:16-alpine", username=ADMIN_USER, password=ADMIN_PASSWORD, dbname=DB_NAME
    )
    container.start()
    try:
        yield container
    finally:
        container.stop()


def _host_port(container: PostgresContainer) -> tuple[str, int]:
    return container.get_container_host_ip(), int(container.get_exposed_port(5432))


async def _admin_connection(container: PostgresContainer) -> psycopg.AsyncConnection:
    host, port = _host_port(container)
    return await psycopg.AsyncConnection.connect(
        host=host, port=port, dbname=DB_NAME, user=ADMIN_USER, password=ADMIN_PASSWORD
    )


@pytest.fixture(scope="module")
def schema_ready(postgres_container: PostgresContainer) -> PostgresContainer:
    async def _setup() -> None:
        conn = await _admin_connection(postgres_container)
        async with conn.cursor() as cur:
            await cur.execute("CREATE ROLE dp_reader LOGIN PASSWORD 'reader-pw'")
            await cur.execute("CREATE ROLE dp_writer LOGIN PASSWORD 'writer-pw'")
            await cur.execute("CREATE TYPE mood AS ENUM ('sad', 'ok', 'happy')")
            await cur.execute(
                """
                CREATE TABLE customer (
                    customer_id serial PRIMARY KEY,
                    name text NOT NULL,
                    email text UNIQUE,
                    mood mood DEFAULT 'ok',
                    CHECK (length(name) > 0)
                )
                """
            )
            await cur.execute(
                """
                CREATE TABLE orders (
                    order_id serial PRIMARY KEY,
                    customer_id integer NOT NULL REFERENCES customer(customer_id),
                    amount numeric(10, 2) NOT NULL
                )
                """
            )
            await cur.execute(
                "CREATE TABLE serial_items (id serial PRIMARY KEY, name text, "
                "created_at timestamptz DEFAULT now())"
            )
            await cur.execute("CREATE TABLE source_names (id integer PRIMARY KEY, name text)")
            await cur.execute("INSERT INTO source_names VALUES (1, 'src1'), (2, 'src2')")
            await cur.execute("CREATE TABLE parent (id integer PRIMARY KEY)")
            await cur.execute(
                "CREATE TABLE child (id integer PRIMARY KEY, "
                "parent_id integer REFERENCES parent ON DELETE CASCADE)"
            )
            await cur.execute("CREATE INDEX ix_orders_customer_id ON orders (customer_id)")
            await cur.execute("GRANT USAGE ON SCHEMA public TO dp_reader, dp_writer")
            await cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO dp_reader")
            await cur.execute(
                "GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO dp_writer"
            )
            await cur.execute("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO dp_writer")
            for i in range(5):
                await cur.execute(
                    "INSERT INTO customer (name, email) VALUES (%s, %s)",
                    (f"user{i}", f"user{i}@example.com"),
                )
                await cur.execute(
                    "INSERT INTO orders (customer_id, amount) VALUES (%s, %s)", (i + 1, 10 * i)
                )
            await cur.execute("ANALYZE")
        await conn.commit()
        await conn.close()

    asyncio.run(_setup())
    return postgres_container


@pytest.fixture
def db_env(
    schema_ready: PostgresContainer, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PostgresContainer]:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()
    yield schema_ready
    get_settings.cache_clear()


@pytest.fixture
async def registry() -> AsyncIterator[PoolRegistry]:
    reg = PoolRegistry()
    yield reg
    await reg.close_all()


def _config(
    container: PostgresContainer, *, with_write_login: bool = True
) -> PostgresConnectionConfig:
    host, port = _host_port(container)
    return PostgresConnectionConfig(
        connection_id="conn_test",
        host=host,
        port=port,
        dbname=DB_NAME,
        ssl_mode="disable",
        read_user="dp_reader",
        read_password="reader-pw",
        write_user="dp_writer" if with_write_login else None,
        write_password="writer-pw" if with_write_login else None,
    )


def _limits(**overrides: object) -> Limits:
    base: dict[str, object] = {
        "max_rows": 500,
        "max_plan_cost": 1_000_000,
        "max_plan_rows": 10_000_000,
        "statement_timeout_ms": 5_000,
    }
    base.update(overrides)
    return Limits(**base)  # type: ignore[arg-type]


ALLOWED_TABLES = frozenset({"public.customer", "public.orders"})


# ---- R8: introspection ----------------------------------------------------------------------


async def test_introspect_returns_expected_schema(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    snapshot = await connector.introspect()

    assert "public" in snapshot.schemas
    assert snapshot.allowed_tables == {
        "public.customer",
        "public.orders",
        "public.serial_items",
        "public.source_names",
        "public.parent",
        "public.child",
    }

    by_name = {table.name: table for table in snapshot.tables}
    customer = by_name["customer"]
    assert customer.primary_key is not None
    assert customer.primary_key.columns == ("customer_id",)
    assert any(uc.columns == ("email",) for uc in customer.unique_constraints)
    assert customer.check_constraints
    assert customer.estimated_row_count is not None

    orders = by_name["orders"]
    assert orders.foreign_keys
    fk = orders.foreign_keys[0]
    assert fk.referenced_table == "customer"
    assert fk.referenced_columns == ("customer_id",)
    assert any(idx.columns == ("customer_id",) for idx in orders.indexes)

    assert snapshot.enum_types
    mood = next(e for e in snapshot.enum_types if e.name == "mood")
    assert mood.labels == ("sad", "ok", "happy")


async def test_introspect_records_fk_on_delete_rule(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    snapshot = await PostgresConnector(_config(db_env), registry=registry).introspect()
    rules = {
        t.name: [fk.on_delete for fk in t.foreign_keys]
        for t in snapshot.tables
        if t.name in ("child", "orders")
    }
    assert rules == {"child": ["cascade"], "orders": ["no_action"]}


async def test_introspect_hides_tables_without_select(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    admin = await _admin_connection(db_env)
    async with admin.cursor() as cur:
        await cur.execute("CREATE TABLE secret_table (id serial PRIMARY KEY, value text)")
    await admin.commit()
    await admin.close()
    try:
        connector = PostgresConnector(_config(db_env), registry=registry)
        snapshot = await connector.introspect()
        assert "public.secret_table" not in snapshot.allowed_tables
    finally:
        admin2 = await _admin_connection(db_env)
        async with admin2.cursor() as cur:
            await cur.execute("DROP TABLE secret_table")
        await admin2.commit()
        await admin2.close()


# ---- R7: run_read, limits, truncation, cost, timeout ----------------------------------------


async def test_run_read_returns_rows(db_env: PostgresContainer, registry: PoolRegistry) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    sql = validate_sql(
        "SELECT customer_id, name FROM customer ORDER BY customer_id",
        allowed_tables=ALLOWED_TABLES,
        params={},
    )
    result = await connector.run_read(sql, _limits())
    assert result.row_count == 5
    assert result.truncated is False
    assert result.rows[0][1] == "user0"


async def test_run_read_truncates_at_max_rows(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    sql = validate_sql(
        "SELECT customer_id FROM customer ORDER BY customer_id",
        allowed_tables=ALLOWED_TABLES,
        params={},
    )
    result = await connector.run_read(sql, _limits(max_rows=2))
    assert result.row_count == 2
    assert result.truncated is True


async def test_run_read_rejects_expensive_plan(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    sql = validate_sql("SELECT * FROM customer", allowed_tables=ALLOWED_TABLES, params={})
    with pytest.raises(QueryTooExpensive):
        await connector.run_read(sql, _limits(max_plan_cost=0, max_plan_rows=0))


async def test_run_read_bound_parameters_filter_correctly(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    """Proves parameter VALUES (not just names) reach the driver: a mismatched value must not
    silently match every row."""
    connector = PostgresConnector(_config(db_env), registry=registry)
    sql = validate_sql(
        "SELECT name FROM customer WHERE name = :name",
        allowed_tables=ALLOWED_TABLES,
        params={"name": "user2"},
    )
    result = await connector.run_read(sql, _limits())
    assert result.row_count == 1
    assert result.rows[0][0] == "user2"


async def test_run_read_treats_an_injection_shaped_argument_as_a_literal_value(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    """An MCP tool-call argument that looks like a SQL-injection payload (e.g. a caller passing
    `"' OR '1'='1"` or a stacked statement as a *value*) must never change the query: bound
    parameters carry values, never SQL text, so this must behave exactly like any other string
    that simply doesn't match a row - not return every row, not execute a second statement."""
    connector = PostgresConnector(_config(db_env), registry=registry)
    payload = "' OR '1'='1"
    sql = validate_sql(
        "SELECT name FROM customer WHERE name = :name",
        allowed_tables=ALLOWED_TABLES,
        params={"name": payload},
    )
    result = await connector.run_read(sql, _limits())
    assert result.row_count == 0

    stacked_payload = "user2'; DROP TABLE customer; --"
    sql_stacked = validate_sql(
        "SELECT name FROM customer WHERE name = :name",
        allowed_tables=ALLOWED_TABLES,
        params={"name": stacked_payload},
    )
    result_stacked = await connector.run_read(sql_stacked, _limits())
    assert result_stacked.row_count == 0
    # the table must still exist and still have all 5 rows - no statement was executed via the
    # bound value
    verify_sql = validate_sql(
        "SELECT count(*) FROM customer", allowed_tables=ALLOWED_TABLES, params={}
    )
    verify_result = await connector.run_read(verify_sql, _limits())
    assert verify_result.rows[0][0] == 5


async def test_run_read_times_out_and_pool_stays_healthy(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    slow_sql = ValidatedSQL(
        normalized_sql="SELECT pg_sleep(2)",
        statement_type="select",
        params={},
        referenced_tables=frozenset(),
    )
    with pytest.raises(QueryTimeout):
        await connector.run_read(slow_sql, _limits(statement_timeout_ms=200))

    # the pool must still be usable afterwards (R5: "the connection returns to the pool healthy")
    sql = validate_sql("SELECT 1 AS one", allowed_tables=ALLOWED_TABLES, params={})
    result = await connector.run_read(sql, _limits())
    assert result.rows == [[1]]


# ---- R5: pool max enforced -------------------------------------------------------------------


async def test_pool_max_is_enforced(db_env: PostgresContainer, registry: PoolRegistry) -> None:
    get_settings.cache_clear()
    import os

    os.environ["DB_POOL_MAX"] = "2"
    get_settings.cache_clear()
    try:
        connector = PostgresConnector(_config(db_env), registry=registry)
        slow_sql = ValidatedSQL(
            normalized_sql="SELECT pg_sleep(1)",
            statement_type="select",
            params={},
            referenced_tables=frozenset(),
        )

        async def _one() -> None:
            await connector.run_read(slow_sql, _limits(statement_timeout_ms=5_000))

        await asyncio.gather(*(_one() for _ in range(4)))

        admin = await _admin_connection(db_env)
        async with admin.cursor() as cur:
            await cur.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'datapilot'"
            )
            row = await cur.fetchone()
        await admin.close()
        # by the time we check, the bursts have finished, but max_size=2 must have held during
        # the run: verified indirectly by all 4 completing without error above, and no leak now.
        assert row is not None and row[0] <= 2
    finally:
        os.environ.pop("DB_POOL_MAX", None)
        get_settings.cache_clear()


# ---- R4: connection test checks --------------------------------------------------------------


async def test_read_login_checks_pass_for_dp_reader(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    async with connector.connect("read") as conn:
        results = await checks_mod.run_read_login_checks(
            conn, role="dp_reader", dbname=DB_NAME, ssl_mode="disable"
        )
    failures = [r for r in results if not r.ok]
    assert failures == []


async def test_read_login_checks_detect_insert_privilege(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    admin = await _admin_connection(db_env)
    async with admin.cursor() as cur:
        await cur.execute("GRANT INSERT ON customer TO dp_reader")
    await admin.commit()
    await admin.close()
    try:
        connector = PostgresConnector(_config(db_env), registry=registry)
        async with connector.connect("read") as conn:
            results = await checks_mod.run_read_login_checks(
                conn, role="dp_reader", dbname=DB_NAME, ssl_mode="disable"
            )
        write_check = next(r for r in results if r.name == "no_table_write_privilege")
        assert write_check.ok is False
        assert "customer" in write_check.detail
    finally:
        admin2 = await _admin_connection(db_env)
        async with admin2.cursor() as cur:
            await cur.execute("REVOKE INSERT ON customer FROM dp_reader")
        await admin2.commit()
        await admin2.close()


async def test_write_login_checks_report_writable_tables_and_no_warnings(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    async with connector.connect("write") as conn:
        results = await checks_mod.run_write_login_checks(conn, role="dp_writer")
    writable = next(r for r in results if r.name == "has_writable_tables")
    assert writable.ok is True
    assert writable.is_warning is False

    no_delete = next(r for r in results if r.name == "no_delete_truncate_create")
    assert no_delete.ok is True
    assert no_delete.is_warning is False


async def test_write_login_checks_warn_on_delete(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    admin = await _admin_connection(db_env)
    async with admin.cursor() as cur:
        await cur.execute("GRANT DELETE, TRUNCATE ON orders TO dp_writer")
    await admin.commit()
    await admin.close()
    try:
        connector = PostgresConnector(_config(db_env), registry=registry)
        async with connector.connect("write") as conn:
            results = await checks_mod.run_write_login_checks(conn, role="dp_writer")
        no_delete = next(r for r in results if r.name == "no_delete_truncate_create")
        assert no_delete.ok is True
        assert no_delete.is_warning is True
        assert "orders" in no_delete.detail
        assert "used by delete tools" in no_delete.detail
        assert "TRUNCATE on: public.orders (TRUNCATE)" in no_delete.detail
        assert no_delete.detail.endswith("(allowed; the platform blocks these statements anyway)")
    finally:
        admin2 = await _admin_connection(db_env)
        async with admin2.cursor() as cur:
            await cur.execute("REVOKE DELETE, TRUNCATE ON orders FROM dp_writer")
        await admin2.commit()
        await admin2.close()


# ---- preview_write / apply_write (SPEC-009 R3/R6/R7, acceptance #4/#5/#7/#8/#16) -----------


def _write_sql(order_id: int, amount: str = "999.00") -> ValidatedWriteSQL:
    return ValidatedWriteSQL(
        normalized_sql=f"UPDATE orders SET amount = {amount} WHERE order_id = {order_id}",
        statement_kind="update",
        table="public.orders",
        pk_columns=("order_id",),
        params={},
        select_before_sql=f"SELECT * FROM orders WHERE order_id = {order_id}",
    )


async def test_preview_write_rolls_back_and_reports_the_diff(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    preview = await connector.preview_write(
        _write_sql(1), max_preview_rows=100, statement_timeout_ms=5_000, rule_checker=None
    )
    assert preview.affected_count == 1
    assert preview.rows[0].before is not None
    assert preview.rows[0].after["amount"] == 999.00
    assert "amount" in preview.rows[0].changed_columns

    # rolled back: a fresh read sees the original value, not 999.00
    async with connector.connect("read") as conn, conn.cursor() as cur:
        await cur.execute("SELECT amount FROM orders WHERE order_id = 1")
        row = await cur.fetchone()
    assert row is not None
    assert row[0] != 999.00


async def test_apply_write_commits_exactly_once(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    sql = _write_sql(2, amount="42.50")
    preview = await connector.preview_write(
        sql, max_preview_rows=100, statement_timeout_ms=5_000, rule_checker=None
    )

    committed: list[tuple[object, str]] = []

    async def before_commit(result: object, xid8: str) -> None:
        committed.append((result, xid8))

    result = await connector.apply_write(
        sql,
        expected_key_set_hash=preview.key_set_hash,
        statement_timeout_ms=5_000,
        rule_checker=None,
        before_commit=before_commit,
    )
    assert result.affected_rows == 1
    assert len(committed) == 1

    async with connector.connect("read") as conn, conn.cursor() as cur:
        await cur.execute("SELECT amount FROM orders WHERE order_id = 2")
        row = await cur.fetchone()
    assert row is not None
    assert float(row[0]) == 42.50


async def test_apply_write_detects_key_set_conflict(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    sql = _write_sql(3, amount="7.00")
    with pytest.raises(WriteConflict):
        await connector.apply_write(
            sql,
            expected_key_set_hash="stale-hash-that-will-never-match",
            statement_timeout_ms=5_000,
            rule_checker=None,
        )
    # rolled back: order 3's amount is unchanged
    async with connector.connect("read") as conn, conn.cursor() as cur:
        await cur.execute("SELECT amount FROM orders WHERE order_id = 3")
        row = await cur.fetchone()
    assert row is not None
    assert float(row[0]) != 7.00


async def test_xact_status_reports_committed_and_aborted(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)

    # committed: a plain write login transaction that commits.
    async with connector.connect("write") as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT pg_current_xact_id()")
            committed_xid = str((await cur.fetchone())[0])  # type: ignore[index]
            await cur.execute("UPDATE orders SET amount = amount WHERE order_id = 4")
        await conn.commit()
    assert await connector.xact_status(committed_xid) == "committed"

    # aborted: start a transaction, read its xid8, then roll back.
    async with connector.connect("write") as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT pg_current_xact_id()")
            aborted_xid = str((await cur.fetchone())[0])  # type: ignore[index]
            await cur.execute("UPDATE orders SET amount = amount WHERE order_id = 5")
        await conn.rollback()
    assert await connector.xact_status(aborted_xid) == "aborted"


# ---- INSERT fingerprint and DELETE (SPEC-022 R3/R11) --------------------------------------

_WRITABLE = {
    "public.serial_items": ("id",),
    "public.parent": ("id",),
    "public.child": ("id",),
}
_READABLE = frozenset({"public.source_names", "public.serial_items"})


def _validated(sql: str, params: dict[str, object] | None = None, **kw: bool) -> ValidatedWriteSQL:
    return validate_write(
        sql, writable_tables=_WRITABLE, readable_tables=_READABLE, params=params, **kw
    )


async def _admin_exec(container: PostgresContainer, sql: str) -> None:
    admin = await _admin_connection(container)
    async with admin.cursor() as cur:
        await cur.execute(sql)  # type: ignore[arg-type]
    await admin.commit()
    await admin.close()


async def test_insert_with_serial_key_previews_then_applies_without_conflict(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    v = _validated("INSERT INTO public.serial_items (name) VALUES (:n)", {"n": "a"})
    preview = await connector.preview_write(
        v, max_preview_rows=10, statement_timeout_ms=5_000, rule_checker=None
    )
    result = await connector.apply_write(
        v,
        expected_key_set_hash=preview.key_set_hash,
        statement_timeout_ms=5_000,
        rule_checker=None,
    )
    assert result.affected_rows == 1


async def test_insert_naming_run_time_computed_columns_applies_without_conflict(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    v = _validated(
        "INSERT INTO public.serial_items (id, name, created_at) VALUES (DEFAULT, :n, now())",
        {"n": "b"},
    )
    preview = await connector.preview_write(
        v, max_preview_rows=10, statement_timeout_ms=5_000, rule_checker=None
    )
    result = await connector.apply_write(
        v,
        expected_key_set_hash=preview.key_set_hash,
        statement_timeout_ms=5_000,
        rule_checker=None,
    )
    assert result.affected_rows == 1


async def test_insert_select_conflicts_when_its_source_rows_change(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    connector = PostgresConnector(_config(db_env), registry=registry)
    v = _validated("INSERT INTO public.serial_items (name) SELECT name FROM public.source_names")
    preview = await connector.preview_write(
        v, max_preview_rows=10, statement_timeout_ms=5_000, rule_checker=None
    )
    await _admin_exec(db_env, "UPDATE source_names SET name = 'changed' WHERE id = 1")
    with pytest.raises(WriteConflict):
        await connector.apply_write(
            v,
            expected_key_set_hash=preview.key_set_hash,
            statement_timeout_ms=5_000,
            rule_checker=None,
        )


async def test_delete_preview_shows_deleted_rows_and_apply_removes_them(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    await _admin_exec(db_env, "GRANT DELETE ON serial_items TO dp_writer")
    try:
        await _admin_exec(db_env, "INSERT INTO serial_items (name) VALUES ('del-me')")
        connector = PostgresConnector(_config(db_env), registry=registry)
        v = _validated(
            "DELETE FROM public.serial_items WHERE name = :n", {"n": "del-me"}, allow_delete=True
        )
        preview = await connector.preview_write(
            v, max_preview_rows=10, statement_timeout_ms=5_000, rule_checker=None
        )
        assert preview.statement_kind == "delete"
        assert preview.rows[0].after is None
        assert preview.rows[0].before is not None
        assert preview.rows[0].before["name"] == "del-me"
        result = await connector.apply_write(
            v,
            expected_key_set_hash=preview.key_set_hash,
            statement_timeout_ms=5_000,
            rule_checker=None,
        )
        assert result.affected_rows == preview.affected_count
        async with connector.connect("read") as conn, conn.cursor() as cur:
            await cur.execute("SELECT count(*) FROM serial_items WHERE name = 'del-me'")
            row = await cur.fetchone()
        assert row is not None and row[0] == 0
    finally:
        await _admin_exec(db_env, "REVOKE DELETE ON serial_items FROM dp_writer")
