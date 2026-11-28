import os
import subprocess
import sys

from testcontainers.community.postgres import PostgresContainer

from tests.conftest import DEFAULT_ENV


def _run_alembic(*args: str, env: dict[str, str]) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_migrate_twice_is_idempotent_and_downgrade_upgrade_works() -> None:
    with PostgresContainer(
        "postgres:16-alpine", username="postgres", password="postgres", dbname="datapilot"
    ) as postgres:
        env = dict(os.environ)
        env.update(DEFAULT_ENV)
        env["DATABASE_URL"] = postgres.get_connection_url().replace("psycopg2", "psycopg")

        _run_alembic("upgrade", "head", env=env)
        _run_alembic("upgrade", "head", env=env)
        _run_alembic("downgrade", "base", env=env)
        _run_alembic("upgrade", "head", env=env)


def test_single_alembic_head() -> None:
    env = dict(os.environ)
    env.update(DEFAULT_ENV)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "heads"], env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
    heads = [line for line in result.stdout.splitlines() if line.strip()]
    assert len(heads) == 1, f"expected exactly one Alembic head, got: {heads}"
