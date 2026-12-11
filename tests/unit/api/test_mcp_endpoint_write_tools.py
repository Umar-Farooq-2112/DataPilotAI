"""SPEC-022 API surface: multi-statement and delete tools on create/patch, with effects returned.
Route functions are called directly with the gateway faked - no database needed."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from apps.api.errors import ApiError
from apps.api.routes import mcp_endpoints as routes
from core.channels.models import ChannelEndpoint
from core.common.tenancy import tenant_context
from core.connectors.base import (
    ColumnSnapshot,
    ForeignKeySnapshot,
    PrimaryKeySnapshot,
    SchemaSnapshot,
    TableSnapshot,
)


@pytest.fixture(autouse=True)
def _env(base_env: None) -> Iterator[None]:
    with tenant_context("ten_1"):
        yield


def _col(name: str) -> ColumnSnapshot:
    return ColumnSnapshot(
        name=name,
        data_type="integer",
        nullable=True,
        has_default=False,
        is_identity=False,
        is_generated=False,
    )


def _table(name: str, cols: tuple[str, ...], fk: bool = False) -> TableSnapshot:
    fks = (
        (
            ForeignKeySnapshot(
                name="fk",
                columns=("order_id",),
                referenced_schema="public",
                referenced_table="orders",
                referenced_columns=("id",),
                on_delete="cascade",
            ),
        )
        if fk
        else ()
    )
    return TableSnapshot(
        schema_name="public",
        name=name,
        kind="table",
        columns=tuple(_col(c) for c in cols),
        primary_key=PrimaryKeySnapshot(name=f"{name}_pk", columns=("id",)),
        foreign_keys=fks,
    )


_SNAPSHOT = SchemaSnapshot(
    schemas=("public",),
    tables=(
        _table("orders", ("id", "status")),
        _table("order_lines", ("id", "order_id", "qty"), fk=True),
    ),
)
_TABLES = ["public.orders", "public.order_lines"]

_MULTI = {
    "name": "place_order",
    "description": "Create an order with one line",
    "kind": "write",
    "write_policy": "auto",
    "params_schema": {
        "type": "object",
        "properties": {
            "status": {"type": "string", "maxLength": 20},
            "qty": {"type": "integer", "minimum": 1, "maximum": 100},
        },
        "required": ["status", "qty"],
    },
    "steps": [
        {"sql": "INSERT INTO public.orders (status) VALUES (:status)"},
        {
            "sql": "INSERT INTO public.order_lines (order_id, qty) VALUES (:order_id, :qty)",
            "refs": {"order_id": {"step": 1, "column": "id"}},
        },
    ],
}

_DELETE = {
    "name": "remove_order",
    "description": "Delete one order",
    "kind": "write",
    "params_schema": {
        "type": "object",
        "properties": {"id": {"type": "integer", "minimum": 1}},
        "required": ["id"],
    },
    "sql": "DELETE FROM public.orders WHERE id = :id",
}


def _endpoint(tools: list[dict[str, Any]] | None = None) -> ChannelEndpoint:
    return ChannelEndpoint(
        id="ep_1",
        tenant_id="ten_1",
        project_id="prj_1",
        connection_id="conn_1",
        type="mcp",
        scope={"name": "ep", "tables": _TABLES, "tools": tools or []},
        token_hash="x",
        enabled=True,
        created_at=datetime.now(UTC),
    )


@pytest.fixture(autouse=True)
def fakes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes, "_require_analysis", AsyncMock())
    monkeypatch.setattr(
        routes.gateway,
        "get_connection",
        AsyncMock(
            return_value=SimpleNamespace(id="conn_1", project_id="prj_1", write_secret_ref="s")
        ),
    )
    monkeypatch.setattr(
        routes.gateway,
        "get_latest_schema_snapshot",
        AsyncMock(return_value=SimpleNamespace(id="snap_1", snapshot=_SNAPSHOT.model_dump())),
    )
    monkeypatch.setattr(routes, "load_knowledge_map", AsyncMock(return_value=None))
    monkeypatch.setattr(routes, "get_secrets_store", lambda: object())
    monkeypatch.setattr(routes, "record_audit", AsyncMock())


def _session() -> MagicMock:
    session = MagicMock()
    session.flush = AsyncMock()
    session.add.side_effect = lambda e: setattr(e, "created_at", datetime.now(UTC))
    return session


async def _create(tool: dict[str, Any], ack_delete: bool = False) -> Any:
    body = routes.McpEndpointCreateRequest(
        connection_id="conn_1",
        name="ep",
        tables=_TABLES,
        tools=[routes.ToolIn(**tool)],
        acknowledge_write_tools=True,
        acknowledge_delete_tools=ack_delete,
    )
    return await routes.create_mcp_endpoint_route(body, _session(), SimpleNamespace(id="usr_1"))


def _tool(out: Any, name: str) -> routes.ToolOut:
    return next(t for t in out.tools if t.name == name)


async def test_create_with_multi_statement_tool_returns_steps_and_effects() -> None:
    out = await _create(_MULTI)
    tool = _tool(out, "place_order")
    assert [s.refs for s in tool.steps][1]["order_id"].step == 1
    assert tool.sql == ""
    assert tool.write_policy == "auto"
    assert tool.effects is not None
    assert tool.effects.multi_statement and tool.effects.kinds == ("insert",)


async def test_create_rejects_invalid_ref_with_statement_number() -> None:
    bad = {**_MULTI, "steps": [_MULTI["steps"][0], {**_MULTI["steps"][1], "refs": {
        "order_id": {"step": 2, "column": "id"}}}]}
    with pytest.raises(ApiError) as exc:
        await _create(bad)
    assert (exc.value.status_code, exc.value.code) == (422, "invalid_step_reference")
    assert "statement 2" in exc.value.message


async def test_delete_tool_requires_delete_acknowledgement() -> None:
    with pytest.raises(ApiError) as exc:
        await _create(_DELETE)
    assert (exc.value.status_code, exc.value.code) == (422, "acknowledgment_required")
    assert exc.value.message == "set acknowledge_delete_tools to add tools that delete rows"

    out = await _create(_DELETE, ack_delete=True)
    effects = _tool(out, "remove_order").effects
    assert effects is not None and effects.kinds == ("delete",)
    assert effects.cascades_to == ("public.order_lines",)


async def test_sql_only_tool_in_still_accepted() -> None:
    tool = {
        "name": "set_status",
        "description": "Set an order status",
        "kind": "write",
        "params_schema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer", "minimum": 1},
                "status": {"type": "string", "maxLength": 20},
            },
            "required": ["id", "status"],
        },
        "sql": "UPDATE public.orders SET status = :status WHERE id = :id",
    }
    out = await _create(tool)
    got = _tool(out, "set_status")
    assert got.steps == [] and got.sql.startswith("UPDATE")
    assert got.effects is not None and got.effects.kinds == ("update",)


async def test_patch_adds_a_multi_statement_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes, "_get_endpoint_or_404", AsyncMock(return_value=_endpoint()))
    body = routes.McpEndpointPatchRequest(tools=[routes.ToolIn(**_MULTI)])
    out = await routes.patch_mcp_endpoint_route(
        "ep_1", body, _session(), SimpleNamespace(id="usr_1")
    )
    tool = _tool(out, "place_order")
    assert len(tool.steps) == 2 and tool.effects is not None and tool.effects.multi_statement


async def test_patch_delete_tool_requires_acknowledgement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes, "_get_endpoint_or_404", AsyncMock(return_value=_endpoint()))
    body = routes.McpEndpointPatchRequest(tools=[routes.ToolIn(**_DELETE)])
    with pytest.raises(ApiError) as exc:
        await routes.patch_mcp_endpoint_route("ep_1", body, _session(), SimpleNamespace(id="u"))
    assert exc.value.code == "acknowledgment_required"
