"""SPEC-018 R5: `POST /v1/mcp-endpoints` and `POST /v1/mcp-endpoints/draft-tools` are blocked
until the connection has a `succeeded` analysis run (when `REQUIRE_CONNECTION_ANALYSIS` is on);
`PATCH /v1/mcp-endpoints/{id}` never is. Route functions are called directly with the gateway and
`latest_analysis_status` faked - no database needed."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from apps.api.errors import ApiError
from apps.api.routes import mcp_endpoints as routes
from core.channels.models import ChannelEndpoint
from core.common.settings import get_settings
from core.common.tenancy import tenant_context


class _PastGate(Exception):
    """Raised by the faked snapshot lookup: proves the route got past the gate."""


@pytest.fixture(autouse=True)
def _env(base_env: None) -> Iterator[None]:
    with tenant_context("ten_1"):
        yield


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    status = AsyncMock(return_value=None)
    snapshot = AsyncMock(side_effect=_PastGate)
    synth = AsyncMock(side_effect=_PastGate)
    monkeypatch.setattr(routes, "latest_analysis_status", status)
    monkeypatch.setattr(
        routes.gateway, "get_connection", AsyncMock(return_value=SimpleNamespace(id="conn_1"))
    )
    monkeypatch.setattr(routes.gateway, "get_latest_schema_snapshot", snapshot)
    monkeypatch.setattr(routes, "synthesize_tools", synth)
    monkeypatch.setattr(routes, "get_secrets_store", lambda: object())
    monkeypatch.setattr(routes, "get_gateway", lambda: object())
    return SimpleNamespace(status=status, snapshot=snapshot, synth=synth)


async def _create() -> Any:
    body = routes.McpEndpointCreateRequest(
        connection_id="conn_1", name="ep", tables=["public.orders"]
    )
    return await routes.create_mcp_endpoint_route(body, AsyncMock(), SimpleNamespace(id="usr_1"))


async def _draft() -> Any:
    body = routes.DraftToolsRequest(connection_id="conn_1", prompt="list orders by status")
    return await routes.draft_mcp_tools_route(body, AsyncMock(), SimpleNamespace(id="usr_1"))


GATED = [_create, _draft]


@pytest.mark.parametrize("call", GATED)
@pytest.mark.parametrize("status", [None, "failed", "cancelled"])
async def test_gate_rejects_analysis_required(
    fakes: SimpleNamespace, call: Any, status: str | None
) -> None:
    fakes.status.return_value = status
    with pytest.raises(ApiError) as exc:
        await call()
    assert (exc.value.status_code, exc.value.code) == (422, "analysis_required")
    fakes.status.assert_awaited_once()
    assert fakes.status.await_args.args[1] == "conn_1"
    fakes.snapshot.assert_not_awaited()
    fakes.synth.assert_not_awaited()


@pytest.mark.parametrize("call", GATED)
@pytest.mark.parametrize("status", ["queued", "running", "waiting_approval"])
async def test_gate_rejects_analysis_in_progress(
    fakes: SimpleNamespace, call: Any, status: str
) -> None:
    fakes.status.return_value = status
    with pytest.raises(ApiError) as exc:
        await call()
    assert (exc.value.status_code, exc.value.code) == (422, "analysis_in_progress")
    fakes.snapshot.assert_not_awaited()
    fakes.synth.assert_not_awaited()


@pytest.mark.parametrize("call", GATED)
async def test_gate_passes_once_analysis_succeeded(fakes: SimpleNamespace, call: Any) -> None:
    fakes.status.return_value = "succeeded"
    with pytest.raises(_PastGate):
        await call()


@pytest.mark.parametrize("call", GATED)
async def test_gate_is_off_when_flag_is_false(
    fakes: SimpleNamespace, call: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REQUIRE_CONNECTION_ANALYSIS", "false")
    get_settings.cache_clear()
    with pytest.raises(_PastGate):
        await call()
    fakes.status.assert_not_awaited()


async def test_patch_is_never_gated(
    fakes: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    endpoint = ChannelEndpoint(
        id="ep_1",
        tenant_id="ten_1",
        project_id="prj_1",
        connection_id="conn_1",
        type="mcp",
        scope={"name": "ep", "tables": ["public.orders"], "tools": [{"name": "get_orders"}]},
        token_hash="x",
        enabled=True,
        created_at=datetime.now(UTC),
    )
    monkeypatch.setattr(routes, "_get_endpoint_or_404", AsyncMock(return_value=endpoint))
    monkeypatch.setattr(routes, "record_audit", AsyncMock())
    body = routes.McpEndpointPatchRequest(remove_tools=["get_orders"])

    out = await routes.patch_mcp_endpoint_route(
        "ep_1", body, AsyncMock(), SimpleNamespace(id="usr_1")
    )

    assert out.tools == []
    fakes.status.assert_not_awaited()
