"""R12/R13/AC16/AC19 (API layer only; UI/Playwright is out of scope for this environment — see
this spec's "Implemented" section): create an agent from JSON, publish it, run it manually, poll
the run via the HTTP API, and cancel — against the real FastAPI app, Postgres and Redis.
"""

import os
import subprocess
import sys
from collections.abc import AsyncIterator

import pytest
from fastapi.testclient import TestClient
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
from core.common.secrets import LocalFileSecretsStore, get_secrets_store
from core.common.settings import get_settings
from core.connectors.models import Connection
from core.workflows.models import Agent
from tests.conftest import DEFAULT_ENV

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "correct-horse-battery-staple"

DEFINITION = {
    "schema_version": 1,
    "name": "api-test",
    "trigger": {"type": "manual", "config": {}},
    "nodes": [
        {
            "id": "xform",
            "type": "transform",
            "version": 1,
            "config": {"source": "trigger.rows", "operations": [{"op": "count"}]},
        },
    ],
    "edges": [],
}


@pytest.fixture
async def api_client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[TestClient, str]]:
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
        get_secrets_store.cache_clear()

        await ensure_defaults()
        settings = get_settings()
        secrets = LocalFileSecretsStore(
            settings.secrets_file, settings.secrets_master_key.get_secret_value()
        )
        connection_id = new_id("conn")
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
            from core.common.models import Project

            project_id = new_id("prj")
            db.add(Project(id=project_id, tenant_id=tenant.id, name="Default"))
            # Secret refs only allow lowercase (core/common/secrets.py's `validate_ref`); the real
            # gateway lowercases the connection id when building one (core/db_gateway/gateway.py's
            # `_secret_ref`), so this fixture must match or a later read of this ref would 404.
            read_secret_ref = f"secret://connections/{connection_id.lower()}/read"
            await secrets.put(
                read_secret_ref,
                '{"username": "dp_reader", "password": "x"}',
            )
            db.add(
                Connection(
                    id=connection_id,
                    tenant_id=tenant.id,
                    project_id=project_id,
                    name="c1",
                    engine="postgres",
                    host="localhost",
                    port=5432,
                    database="d",
                    read_secret_ref=read_secret_ref,
                    status="untested",
                )
            )
            await db.commit()

        try:
            yield TestClient(create_app()), connection_id
        finally:
            get_settings.cache_clear()
            get_engine.cache_clear()
            get_session_factory.cache_clear()
            get_redis.cache_clear()
            get_secrets_store.cache_clear()


def _login(client: TestClient) -> str:
    resp = client.post("/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert resp.status_code == 200
    csrf: str = resp.json()["csrf_token"]
    client.headers["X-CSRF-Token"] = csrf
    return csrf


async def test_create_publish_run_poll_and_cancel_an_agent(
    api_client: tuple[TestClient, str],
) -> None:
    client, connection_id = api_client
    _login(client)

    create_resp = client.post(
        "/v1/agents",
        json={"name": "My agent", "connection_id": connection_id, "definition": DEFINITION},
    )
    assert create_resp.status_code == 201, create_resp.text
    agent_id = create_resp.json()["id"]
    assert create_resp.json()["status"] == "draft"

    publish_resp = client.post(f"/v1/agents/{agent_id}/publish")
    assert publish_resp.status_code == 200, publish_resp.text
    assert publish_resp.json()["status"] == "live"

    run_resp = client.post(f"/v1/agents/{agent_id}/run", json={"input": {"rows": [1, 2]}})
    assert run_resp.status_code == 202, run_resp.text
    run_id = run_resp.json()["run_id"]

    detail_resp = client.get(f"/v1/runs/{run_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["run"]["id"] == run_id
    assert detail_resp.json()["run"]["status"] in ("queued", "running")

    list_resp = client.get("/v1/runs", params={"agent_id": agent_id})
    assert list_resp.status_code == 200
    assert any(r["id"] == run_id for r in list_resp.json())

    cancel_resp = client.post(f"/v1/runs/{run_id}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["id"] == run_id

    pause_resp = client.post(f"/v1/agents/{agent_id}/pause")
    assert pause_resp.status_code == 200
    assert pause_resp.json()["status"] == "paused"

    resume_resp = client.post(f"/v1/agents/{agent_id}/resume")
    assert resume_resp.status_code == 200
    assert resume_resp.json()["status"] == "live"


async def test_create_agent_with_invalid_definition_returns_422_with_pointers(
    api_client: tuple[TestClient, str],
) -> None:
    client, connection_id = api_client
    _login(client)
    first_node = dict(DEFINITION["nodes"][0])  # type: ignore[index]
    bad_definition = {**DEFINITION, "nodes": [{**first_node, "type": "not_a_node"}]}
    resp = client.post(
        "/v1/agents",
        json={"name": "bad", "connection_id": connection_id, "definition": bad_definition},
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"]["code"] == "validation_failed"
    assert any("unknown_node_type" in d["issue"] for d in body["error"]["details"])


async def test_manual_run_on_a_draft_agent_returns_409(api_client: tuple[TestClient, str]) -> None:
    client, connection_id = api_client
    _login(client)
    create_resp = client.post(
        "/v1/agents",
        json={"name": "draft agent", "connection_id": connection_id, "definition": DEFINITION},
    )
    agent_id = create_resp.json()["id"]
    run_resp = client.post(f"/v1/agents/{agent_id}/run", json={})
    assert run_resp.status_code == 409


async def test_publish_then_put_workflow_creates_a_new_draft_version(
    api_client: tuple[TestClient, str],
) -> None:
    client, connection_id = api_client
    _login(client)
    create_resp = client.post(
        "/v1/agents",
        json={"name": "versioned", "connection_id": connection_id, "definition": DEFINITION},
    )
    agent_id = create_resp.json()["id"]
    client.post(f"/v1/agents/{agent_id}/publish")

    update_resp = client.put(f"/v1/agents/{agent_id}/workflow", json={"definition": DEFINITION})
    assert update_resp.status_code == 200
    assert update_resp.json()["version"] == 2
    assert update_resp.json()["status"] == "draft"

    versions_resp = client.get(f"/v1/agents/{agent_id}/versions")
    assert versions_resp.status_code == 200
    assert [v["version"] for v in versions_resp.json()] == [2, 1]


async def test_agent_model_is_reachable_for_sanity(api_client: tuple[TestClient, str]) -> None:
    # A light smoke check that the ORM import path used across these fixtures stays correct.
    assert Agent.__tablename__ == "agents"
