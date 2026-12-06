"""SPEC-017 R1/R2/R4 end-to-end: draft a tool from a prompt, create an endpoint with the drafted
read tool, and run it through the real MCP call path (`test-call`, which runs
`core/channels/mcp/execute.py::dispatch_tool_call` - exactly what a real MCP client call runs) -
against a real sample Postgres database, a real platform Postgres and a real Redis, with only the
LLM call itself faked (the `fake` provider, queued with one canned response).
"""

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from apps.api.app import create_app
from core.common.bootstrap import ensure_defaults
from core.common.db import get_engine, get_session_factory, session_scope
from core.common.ids import new_id
from core.common.models import Project, Tenant, User
from core.common.passwords import hash_password
from core.common.redis import get_redis
from core.common.secrets import get_secrets_store
from core.common.settings import get_settings
from core.connectors.models import Connection
from core.llm_gateway.testing import use_fake_gateway
from core.llm_gateway.types import GenerateResponse, Usage
from tests.conftest import DEFAULT_ENV

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "correct-horse-battery-staple"

SAMPLE_ADMIN_USER = "dp_admin"
SAMPLE_ADMIN_PASSWORD = "admin-pw"
SAMPLE_DB_NAME = "sampledb"


@pytest.fixture(scope="module")
def sample_db() -> Iterator[PostgresContainer]:
    """A real target database (not the platform one) with a `dp_reader` role and a tiny
    `orders` table - the thing the drafted tool's `SELECT` actually runs against."""
    container = PostgresContainer(
        "postgres:16-alpine",
        username=SAMPLE_ADMIN_USER,
        password=SAMPLE_ADMIN_PASSWORD,
        dbname=SAMPLE_DB_NAME,
    )
    container.start()

    async def _setup() -> None:
        import psycopg

        host = container.get_container_host_ip()
        port = int(container.get_exposed_port(5432))
        conn = await psycopg.AsyncConnection.connect(
            host=host,
            port=port,
            dbname=SAMPLE_DB_NAME,
            user=SAMPLE_ADMIN_USER,
            password=SAMPLE_ADMIN_PASSWORD,
        )
        async with conn.cursor() as cur:
            await cur.execute("CREATE ROLE dp_reader LOGIN PASSWORD 'reader-pw'")
            await cur.execute(
                "CREATE TABLE orders (order_id serial PRIMARY KEY, status text NOT NULL)"
            )
            await cur.execute("GRANT USAGE ON SCHEMA public TO dp_reader")
            await cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO dp_reader")
            for status in ("pending", "shipped", "pending"):
                await cur.execute("INSERT INTO orders (status) VALUES (%s)", (status,))
            await cur.execute("ANALYZE")
        await conn.commit()
        await conn.close()

    asyncio.run(_setup())
    try:
        yield container
    finally:
        container.stop()


@pytest.fixture
async def api_client(
    sample_db: PostgresContainer, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[TestClient, str]]:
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
        # SPEC-018's analysis gate is covered in tests/unit/api/test_mcp_analysis_gate.py; this
        # SPEC-017 flow runs on a never-analyzed connection, so it opts out.
        monkeypatch.setenv("REQUIRE_CONNECTION_ANALYSIS", "false")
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
        secrets = get_secrets_store()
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
            project_id = new_id("prj")
            db.add(Project(id=project_id, tenant_id=tenant.id, name="Default"))
            read_secret_ref = f"secret://connections/{connection_id.lower()}/read"
            await secrets.put(
                read_secret_ref, json.dumps({"username": "dp_reader", "password": "reader-pw"})
            )
            db.add(
                Connection(
                    id=connection_id,
                    tenant_id=tenant.id,
                    project_id=project_id,
                    name="sample",
                    engine="postgres",
                    host=sample_db.get_container_host_ip(),
                    port=int(sample_db.get_exposed_port(5432)),
                    database=SAMPLE_DB_NAME,
                    read_secret_ref=read_secret_ref,
                    status="untested",
                )
            )
            await db.commit()

        # The one piece this spec doesn't use the engine for (SPEC-017 runs from a plain API
        # route, not an engine step) - a fake `LLMGateway`, queued with one canned structured
        # response, patched in where `apps/api/routes/mcp_endpoints.py` obtains it.
        handle = use_fake_gateway()
        drafted_tool = {
            "name": "list_orders_by_status",
            "description": "Lists orders with a given status.",
            "kind": "read",
            "sql": "SELECT order_id, status FROM public.orders WHERE status = :status",
            "tables": ["public.orders"],
            "params_schema": {
                "type": "object",
                "properties": {"status": {"type": "string"}},
                "required": ["status"],
            },
            "write_policy": "always",
            "action": "add",
        }
        handle.fake.queue_generate(
            GenerateResponse(
                text=json.dumps({"tools": [drafted_tool], "message": ""}),
                parsed=None,
                tool_calls=[],
                finish_reason="stop",
                usage=Usage(input_tokens=10, output_tokens=10),
                provider="fake",
                model="fake-model",
                latency_ms=1,
            )
        )
        monkeypatch.setattr("apps.api.routes.mcp_endpoints.get_gateway", lambda: handle.gateway)

        try:
            yield TestClient(create_app()), connection_id
        finally:
            get_settings.cache_clear()
            get_engine.cache_clear()
            get_session_factory.cache_clear()
            get_redis.cache_clear()
            get_secrets_store.cache_clear()


def _login(client: TestClient) -> None:
    resp = client.post("/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert resp.status_code == 200, resp.text
    client.headers["X-CSRF-Token"] = resp.json()["csrf_token"]


async def test_draft_create_and_run_a_drafted_read_tool(
    api_client: tuple[TestClient, str],
) -> None:
    client, connection_id = api_client
    _login(client)

    draft_resp = client.post(
        "/v1/mcp-endpoints/draft-tools",
        json={
            "connection_id": connection_id,
            "tables": ["public.orders"],
            "prompt": "list orders by status",
        },
    )
    assert draft_resp.status_code == 200, draft_resp.text
    draft_body = draft_resp.json()
    assert draft_body["failed"] == []
    assert draft_body["tables_used"] == ["public.orders"]
    assert [t["name"] for t in draft_body["tools"]] == ["list_orders_by_status"]
    drafted = draft_body["tools"][0]

    create_resp = client.post(
        "/v1/mcp-endpoints",
        json={
            "connection_id": connection_id,
            "name": "orders endpoint",
            "tables": ["public.orders"],
            "tools": [
                {
                    "name": drafted["name"],
                    "description": drafted["description"],
                    "kind": drafted["kind"],
                    "sql": drafted["sql"],
                    "params_schema": drafted["params_schema"],
                    "columns": drafted["columns"],
                    "write_policy": drafted["write_policy"],
                }
            ],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    endpoint_id = create_resp.json()["id"]
    assert create_resp.json()["read_tool_count"] >= 1

    call_resp = client.post(
        f"/v1/mcp-endpoints/{endpoint_id}/test-call",
        json={"tool": "list_orders_by_status", "arguments": {"status": "pending"}},
    )
    assert call_resp.status_code == 200, call_resp.text
    call_body = call_resp.json()
    assert call_body["status"] == "ok"
    assert call_body["row_count"] == 2
    assert call_body["columns"] == ["order_id", "status"]

    # SPEC-017 R9: PATCH's `remove_tools` actually drops a tool from the endpoint's scope -
    # distinct from `tool_enabled`, which only disables one without removing it.
    patch_resp = client.patch(
        f"/v1/mcp-endpoints/{endpoint_id}",
        json={"remove_tools": ["list_orders_by_status"]},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    assert patch_resp.json()["tools"] == []
    assert patch_resp.json()["read_tool_count"] == 0

    call_after_removal = client.post(
        f"/v1/mcp-endpoints/{endpoint_id}/test-call",
        json={"tool": "list_orders_by_status", "arguments": {"status": "pending"}},
    )
    assert call_after_removal.status_code == 404, call_after_removal.text
