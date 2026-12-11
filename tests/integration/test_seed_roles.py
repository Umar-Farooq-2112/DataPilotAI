"""Tests the role grants from tools/seed/roles.sql (R9 / acceptance criterion 6) against a
throwaway database, independent of the actual Pagila/Chinook downloads (which need network
access and are exercised by `make seed` itself)."""

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from testcontainers.community.postgres import PostgresContainer

ROLES_SQL = Path("tools/seed/roles.sql").read_text()
READER_PASSWORD = "reader-pw"  # noqa: S105 (test-only, throwaway container)
WRITER_PASSWORD = "writer-pw"  # noqa: S105


@pytest.fixture
def sample_db() -> Iterator[PostgresContainer]:
    with PostgresContainer(
        "postgres:16-alpine", username="postgres", password="postgres", dbname="sample"
    ) as postgres:
        dsn = postgres.get_connection_url().replace("postgresql+psycopg2", "postgresql")
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("CREATE TABLE widgets (id serial PRIMARY KEY, name text)")
            script = ROLES_SQL.replace("{{reader_password}}", READER_PASSWORD).replace(
                "{{writer_password}}", WRITER_PASSWORD
            )
            conn.execute(script)
        yield postgres


def _connect_as(postgres: PostgresContainer, user: str, password: str) -> psycopg.Connection:
    return psycopg.connect(
        host=postgres.get_container_host_ip(),
        port=postgres.get_exposed_port(5432),
        dbname="sample",
        user=user,
        password=password,
        autocommit=True,
    )


def test_dp_reader_can_select_but_not_insert(sample_db: PostgresContainer) -> None:
    with _connect_as(sample_db, "dp_reader", READER_PASSWORD) as conn:
        conn.execute("SELECT * FROM widgets")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("INSERT INTO widgets (name) VALUES ('x')")


def test_dp_writer_can_update_but_not_create_table(sample_db: PostgresContainer) -> None:
    dsn = sample_db.get_connection_url().replace("postgresql+psycopg2", "postgresql")
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute("INSERT INTO widgets (name) VALUES ('seed')")

    with _connect_as(sample_db, "dp_writer", WRITER_PASSWORD) as conn:
        conn.execute("UPDATE widgets SET name = 'updated' WHERE name = 'seed'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE should_fail (id serial)")


def test_dp_writer_can_insert_into_a_serial_table_and_delete(sample_db: PostgresContainer) -> None:
    with _connect_as(sample_db, "dp_writer", WRITER_PASSWORD) as conn:
        conn.execute("INSERT INTO widgets (name) VALUES ('x')")
        conn.execute("DELETE FROM widgets WHERE name = 'x'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("TRUNCATE widgets")
