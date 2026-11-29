"""A migrated Postgres + Redis for the llm_gateway integration suite (module-scoped: one pair of
containers for every test in this package, since each test uses its own tenant/provider names and
never needs cleanup between tests)."""

import os
import subprocess
import sys
from collections.abc import Iterator

import pytest
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from core.common.db import get_engine, get_session_factory
from core.common.redis import get_redis
from core.common.settings import get_settings
from core.llm_gateway import get_gateway
from tests.conftest import DEFAULT_ENV


@pytest.fixture(scope="module")
def llm_gateway_env() -> Iterator[dict[str, str]]:
    with (
        PostgresContainer(
            "postgres:16-alpine", username="datapilot", password="datapilot", dbname="datapilot"
        ) as postgres,
        RedisContainer("redis:7-alpine") as redis,
    ):
        database_url = postgres.get_connection_url().replace("psycopg2", "psycopg")
        redis_url = f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"

        env = dict(os.environ)
        env.update(DEFAULT_ENV)
        env["DATABASE_URL"] = database_url
        subprocess.run(  # noqa: ASYNC221 - one-time fixture setup
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )

        yield {"DATABASE_URL": database_url, "REDIS_URL": redis_url}


@pytest.fixture
def llm_gateway_app(
    llm_gateway_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    for key, value in llm_gateway_env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()
    get_redis.cache_clear()
    get_gateway.cache_clear()
    yield
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()
    get_redis.cache_clear()
    get_gateway.cache_clear()
