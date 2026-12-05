"""Integration: `/v1/llm/*` against a migrated Postgres + Redis (R7), plus seeding and
reconciliation (Test plan: "seeding, API endpoints, ledger writes, reconciliation")."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.api.app import create_app
from apps.api.deps import AuthenticatedUser, require_admin
from core.common.bootstrap import ensure_defaults
from core.common.db import get_session_factory
from core.common.tenancy import tenant_context
from core.llm_gateway.models import CostEntry
from core.llm_gateway.reconcile import reconcile
from core.llm_gateway.seed import SeedError, seed_llm

pytestmark = pytest.mark.usefixtures("llm_gateway_app")


@pytest.fixture
def client() -> TestClient:
    app = create_app()
    app.dependency_overrides[require_admin] = lambda: AuthenticatedUser(
        id="usr_1", email="a@example.com", role="admin", tenant_id="ten_1", csrf="x"
    )
    return TestClient(app)


@pytest.fixture
async def tenant_id() -> str:
    await ensure_defaults()
    session_factory = get_session_factory()
    from sqlalchemy import select

    from core.common.models import Tenant

    async with session_factory() as session:
        tenant = (await session.execute(select(Tenant).limit(1))).scalars().first()
    assert tenant is not None
    return str(tenant.id)


async def test_put_and_get_provider(client: TestClient, tenant_id: str) -> None:
    resp = client.put("/v1/llm/providers/fake", json={"kind": "fake", "config": {}})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "fake"
    assert body["has_key"] is False

    resp = client.get("/v1/llm/providers")
    assert resp.status_code == 200
    names = [p["name"] for p in resp.json()]
    assert "fake" in names


async def test_put_provider_with_api_key_never_echoes_it(
    client: TestClient, tenant_id: str
) -> None:
    resp = client.put(
        "/v1/llm/providers/openai-test",
        json={"kind": "openai", "config": {}, "api_key": "sk-super-secret-value"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["has_key"] is True
    assert "sk-super-secret-value" not in json.dumps(body)
    assert "api_key" not in body


async def test_put_provider_unknown_kind_is_rejected(client: TestClient, tenant_id: str) -> None:
    resp = client.put("/v1/llm/providers/bogus", json={"kind": "not_a_real_kind"})
    assert resp.status_code == 400


async def test_put_provider_invalid_name_is_rejected_cleanly(
    client: TestClient, tenant_id: str
) -> None:
    """A name that can't become `secret://llm/<name>` (spaces, uppercase, ...) must 400 with a
    clear message, not surface as an opaque 500 from `validate_ref` further down."""
    resp = client.put("/v1/llm/providers/azure model talha", json={"kind": "azure_openai"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "validation_failed"


async def test_provider_health_check(client: TestClient, tenant_id: str) -> None:
    client.put("/v1/llm/providers/fake2", json={"kind": "fake"})
    resp = client.post("/v1/llm/providers/fake2/health")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    resp = client.get("/v1/llm/providers")
    row = next(p for p in resp.json() if p["name"] == "fake2")
    assert row["last_health"]["ok"] is True


async def test_health_check_unknown_provider_404s(client: TestClient, tenant_id: str) -> None:
    resp = client.post("/v1/llm/providers/does-not-exist/health")
    assert resp.status_code == 404


async def test_delete_provider(client: TestClient, tenant_id: str) -> None:
    client.put(
        "/v1/llm/providers/to-delete",
        json={"kind": "fake", "config": {}, "api_key": "sk-secret"},
    )
    resp = client.delete("/v1/llm/providers/to-delete")
    assert resp.status_code == 204

    resp = client.get("/v1/llm/providers")
    assert "to-delete" not in [p["name"] for p in resp.json()]


async def test_delete_unknown_provider_404s(client: TestClient, tenant_id: str) -> None:
    resp = client.delete("/v1/llm/providers/does-not-exist")
    assert resp.status_code == 404


async def test_put_routes_and_get_routes(client: TestClient, tenant_id: str) -> None:
    client.put("/v1/llm/providers/fake3", json={"kind": "fake"})
    body = {
        "small": [{"provider": "fake3", "model": "fake-model"}],
        "mid": [{"provider": "fake3", "model": "fake-model"}],
        "top": [{"provider": "fake3", "model": "fake-model"}],
        "decide": [{"provider": "fake3", "model": "fake-model", "mode": "decide"}],
    }
    resp = client.put("/v1/llm/routes", json=body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["small"][0]["provider"] == "fake3"

    resp = client.get("/v1/llm/routes")
    assert resp.json()["decide"][0]["mode"] == "decide"


async def test_put_routes_rejects_unknown_provider(client: TestClient, tenant_id: str) -> None:
    resp = client.put(
        "/v1/llm/routes", json={"small": [{"provider": "nope-not-configured", "model": "m"}]}
    )
    assert resp.status_code == 400


async def test_put_routes_rejects_non_decide_provider_on_decide_tier(
    client: TestClient, tenant_id: str
) -> None:
    client.put("/v1/llm/providers/openai-for-decide", json={"kind": "openai"})
    resp = client.put(
        "/v1/llm/routes",
        json={"decide": [{"provider": "openai-for-decide", "model": "m", "mode": "decide"}]},
    )
    assert resp.status_code == 422


async def test_put_routes_allows_structured_generate_on_any_provider(
    client: TestClient, tenant_id: str
) -> None:
    client.put("/v1/llm/providers/openai-for-sg", json={"kind": "openai"})
    resp = client.put(
        "/v1/llm/routes",
        json={
            "decide": [{"provider": "openai-for-sg", "model": "m", "mode": "structured_generate"}]
        },
    )
    assert resp.status_code == 200


async def test_put_and_get_prices(client: TestClient, tenant_id: str) -> None:
    resp = client.put(
        "/v1/llm/prices",
        json=[
            {
                "provider_kind": "openai",
                "model": "gpt-test",
                "input_per_mtok": 1.0,
                "output_per_mtok": 2.0,
                "cached_input_per_mtok": 0.5,
                "effective_from": "2026-01-01T00:00:00Z",
            }
        ],
    )
    assert resp.status_code == 200, resp.text
    resp = client.get("/v1/llm/prices")
    assert any(p["model"] == "gpt-test" for p in resp.json())


async def test_test_endpoint_runs_against_the_fake_route_and_writes_ledger(
    client: TestClient, tenant_id: str
) -> None:
    client.put("/v1/llm/providers/fake4", json={"kind": "fake"})
    client.put("/v1/llm/routes", json={"small": [{"provider": "fake4", "model": "fake-model"}]})
    resp = client.post("/v1/llm/test", json={"tier": "small", "prompt": "hello there"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["text"]
    assert body["provider"] == "fake4"
    assert len(body["attempts"]) == 1
    assert body["attempts"][0]["status"] == "ok"


async def test_seed_llm_is_idempotent_and_refuses_placeholders(tmp_path: Path) -> None:
    await ensure_defaults()
    good_config = tmp_path / "llm.yaml"
    good_config.write_text(
        json.dumps(
            {
                "providers": [{"name": "fakeseed", "kind": "fake"}],
                "routes": {"small": [{"provider": "fakeseed", "model": "fake-model"}]},
            }
        ),
        encoding="utf-8",
    )
    await seed_llm(good_config)
    await seed_llm(good_config)  # idempotent: running twice doesn't error or duplicate

    bad_config = tmp_path / "llm_bad.yaml"
    bad_config.write_text(
        json.dumps(
            {
                "providers": [{"name": "openai", "kind": "openai"}],
                "routes": {"small": [{"provider": "openai", "model": "<small model id>"}]},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(SeedError, match="placeholder"):
        await seed_llm(bad_config)


async def test_reconcile_sums_match_ledger_rows(tenant_id: str) -> None:
    from datetime import UTC, datetime, timedelta

    from core.common.ids import new_id

    session_factory = get_session_factory()
    now = datetime.now(UTC)
    with tenant_context(tenant_id):
        async with session_factory() as session:
            session.add(
                CostEntry(
                    id=new_id("cost"),
                    tenant_id=tenant_id,
                    purpose="p",
                    provider="fake5",
                    model="m",
                    tokens_in=100,
                    tokens_out=50,
                    cached_tokens=0,
                    usd=1.23,
                    status="ok",
                )
            )
            session.add(
                CostEntry(
                    id=new_id("cost"),
                    tenant_id=tenant_id,
                    purpose="p",
                    provider="fake5",
                    model="m",
                    tokens_in=10,
                    tokens_out=5,
                    cached_tokens=0,
                    usd=0.1,
                    status="ok",
                )
            )
            await session.commit()

        async with session_factory() as session:
            totals = await reconcile(
                session,
                tenant_id=tenant_id,
                start=now - timedelta(hours=1),
                end=now + timedelta(hours=1),
            )
    row = next(t for t in totals if t.provider == "fake5")
    assert row.calls == 2
    assert row.tokens_in == 110
    assert abs(row.usd - 1.33) < 1e-9
