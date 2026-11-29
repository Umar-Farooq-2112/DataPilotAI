"""Full login flow, protected routes, logout, rate limiting, CSRF and session expiry
(SPEC-003 AC2-AC9), against real testcontainers Postgres and Redis."""

import asyncio
import hashlib
import os
import subprocess
import sys
from collections.abc import AsyncIterator

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import select
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from apps.api.app import create_app
from core.common.bootstrap import ensure_defaults
from core.common.db import get_engine, get_session_factory, session_scope
from core.common.ids import new_id
from core.common.models import Tenant, User
from core.common.passwords import hash_password
from core.common.redis import get_redis
from core.common.settings import get_settings
from tests.conftest import DEFAULT_ENV

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "correct-horse-battery-staple"


@pytest.fixture
async def auth_client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[TestClient]:
    with (
        PostgresContainer(
            "postgres:16-alpine", username="datapilot", password="datapilot", dbname="datapilot"
        ) as postgres,
        RedisContainer("redis:7-alpine") as redis_container,
    ):
        db_url = postgres.get_connection_url().replace("psycopg2", "psycopg")
        env = dict(os.environ)
        env.update(DEFAULT_ENV)
        env["DATABASE_URL"] = db_url
        subprocess.run(  # noqa: ASYNC221 (one-time fixture setup)
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )

        for key, value in DEFAULT_ENV.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("DATABASE_URL", db_url)
        monkeypatch.setenv(
            "REDIS_URL",
            f"redis://{redis_container.get_container_host_ip()}:"
            f"{redis_container.get_exposed_port(6379)}/0",
        )
        get_settings.cache_clear()
        get_engine.cache_clear()
        get_session_factory.cache_clear()
        get_redis.cache_clear()

        await ensure_defaults()
        async with session_scope() as db:
            tenant = (await db.execute(select(Tenant).limit(1))).scalars().first()
            assert tenant is not None
            db.add(
                User(
                    id=new_id("usr"),
                    tenant_id=tenant.id,
                    email=ADMIN_EMAIL,
                    password_hash=hash_password(ADMIN_PASSWORD),
                    role="admin",
                )
            )
            await db.commit()

        try:
            yield TestClient(create_app())
        finally:
            get_settings.cache_clear()
            get_engine.cache_clear()
            get_session_factory.cache_clear()
            get_redis.cache_clear()


def _login(client: TestClient, email: str, password: str) -> Response:
    return client.post("/v1/auth/login", json={"email": email, "password": password})


async def test_successful_login_sets_cookie_and_returns_csrf(auth_client: TestClient) -> None:
    resp = _login(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    assert resp.status_code == 200
    body = resp.json()
    assert body["user"]["email"] == ADMIN_EMAIL
    assert body["user"]["role"] == "admin"
    assert "csrf_token" in body and body["csrf_token"]

    cookie = resp.cookies.get("dp_session")
    assert cookie is not None

    raw_cookie_header = resp.headers["set-cookie"]
    assert "HttpOnly" in raw_cookie_header
    assert "SameSite=lax" in raw_cookie_header or "SameSite=Lax" in raw_cookie_header

    redis_client = get_redis()
    stored = await redis_client.get("session:" + hashlib.sha256(cookie.encode()).hexdigest())
    assert stored is not None
    assert cookie not in stored  # the raw session id is never stored, only its hash as the key


async def test_wrong_password_and_unknown_email_return_identical_body(
    auth_client: TestClient,
) -> None:
    wrong_password_resp = _login(auth_client, ADMIN_EMAIL, "not-the-password")
    unknown_email_resp = _login(auth_client, "nobody@example.com", "whatever-12345")

    assert wrong_password_resp.status_code == 401
    assert unknown_email_resp.status_code == 401
    assert wrong_password_resp.json() == unknown_email_resp.json()
    assert wrong_password_resp.json()["error"]["code"] == "invalid_credentials"


async def test_rate_limit_blocks_after_five_failures_and_resets_on_success(
    auth_client: TestClient,
) -> None:
    for _ in range(5):
        resp = _login(auth_client, ADMIN_EMAIL, "wrong-password")
        assert resp.status_code == 401

    blocked = _login(auth_client, ADMIN_EMAIL, "wrong-password")
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert int(blocked.headers["Retry-After"]) > 0

    # even the *correct* password is blocked while the window is still open
    still_blocked = _login(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    assert still_blocked.status_code == 429


async def test_successful_login_before_limit_clears_the_counter(auth_client: TestClient) -> None:
    for _ in range(4):
        assert _login(auth_client, ADMIN_EMAIL, "wrong-password").status_code == 401

    assert _login(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD).status_code == 200

    # the counter was cleared, so four more failures do not trip the limiter
    for _ in range(4):
        assert _login(auth_client, ADMIN_EMAIL, "wrong-password").status_code == 401
    assert _login(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD).status_code == 200


async def test_me_requires_a_session(auth_client: TestClient) -> None:
    resp = auth_client.get("/v1/auth/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthenticated"


async def test_me_returns_user_and_csrf_token_with_a_valid_session(
    auth_client: TestClient,
) -> None:
    _login(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD)
    resp = auth_client.get("/v1/auth/me")
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == ADMIN_EMAIL
    assert "csrf_token" in body and body["csrf_token"]


async def test_other_v1_routes_require_auth_login_and_system_info_do_not(
    auth_client: TestClient,
) -> None:
    assert auth_client.get("/v1/system/info").status_code == 200
    assert _login(auth_client, "nobody@example.com", "whatever-12345").status_code == 401
    assert auth_client.post("/v1/auth/logout").status_code == 401


async def test_csrf_required_for_mutating_requests_get_exempt(auth_client: TestClient) -> None:
    login_body = _login(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD).json()
    csrf = login_body["csrf_token"]

    no_token = auth_client.post("/v1/auth/logout")
    assert no_token.status_code == 403
    assert no_token.json()["error"]["code"] == "csrf_failed"

    wrong_token = auth_client.post("/v1/auth/logout", headers={"X-CSRF-Token": "wrong"})
    assert wrong_token.status_code == 403

    # GET needs no CSRF header at all
    assert auth_client.get("/v1/auth/me").status_code == 200

    right_token = auth_client.post("/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert right_token.status_code == 204


async def test_logout_clears_session_and_cookie(auth_client: TestClient) -> None:
    login_body = _login(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD).json()
    csrf = login_body["csrf_token"]

    logout_resp = auth_client.post("/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout_resp.status_code == 204

    me_resp = auth_client.get("/v1/auth/me")
    assert me_resp.status_code == 401


async def test_idle_session_expires_but_activity_extends_it(
    auth_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_TTL_HOURS", str(2 / 3600))  # a 2-second sliding TTL
    get_settings.cache_clear()

    assert _login(auth_client, ADMIN_EMAIL, ADMIN_PASSWORD).status_code == 200

    await asyncio.sleep(1)
    assert auth_client.get("/v1/auth/me").status_code == 200  # activity refreshes the TTL

    await asyncio.sleep(1)
    assert auth_client.get("/v1/auth/me").status_code == 200  # still refreshed in time

    await asyncio.sleep(3)  # now left idle past the 2-second TTL
    assert auth_client.get("/v1/auth/me").status_code == 401
