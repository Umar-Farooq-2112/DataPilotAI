from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from apps.api.app import create_app
from core.common.db import get_engine
from core.common.redis import get_redis
from core.common.settings import get_settings
from tests.conftest import DEFAULT_ENV


@pytest.fixture
def live_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[PostgresContainer, RedisContainer]]:
    postgres = PostgresContainer("postgres:16-alpine")
    redis_container = RedisContainer("redis:7-alpine")
    postgres.start()
    redis_container.start()
    try:
        for key, value in DEFAULT_ENV.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv(
            "DATABASE_URL", postgres.get_connection_url().replace("psycopg2", "psycopg")
        )
        monkeypatch.setenv(
            "REDIS_URL",
            f"redis://{redis_container.get_container_host_ip()}:"
            f"{redis_container.get_exposed_port(6379)}/0",
        )
        get_settings.cache_clear()
        get_engine.cache_clear()
        get_redis.cache_clear()
        yield postgres, redis_container
    finally:
        get_settings.cache_clear()
        get_engine.cache_clear()
        get_redis.cache_clear()
        try:
            redis_container.stop()
        except Exception:
            pass
        postgres.stop()


def test_readyz_ok_when_dependencies_up(
    live_dependencies: tuple[PostgresContainer, RedisContainer],
) -> None:
    client = TestClient(create_app())
    resp = client.get("/readyz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"] == {"postgres": "ok", "redis": "ok"}


def test_readyz_degraded_when_redis_stopped(
    live_dependencies: tuple[PostgresContainer, RedisContainer],
) -> None:
    _, redis_container = live_dependencies
    redis_container.stop()

    client = TestClient(create_app())
    resp = client.get("/readyz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["postgres"] == "ok"
    assert body["checks"]["redis"] != "ok"
