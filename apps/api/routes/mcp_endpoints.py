"""MCP endpoint management API (SPEC-013 R4), under `require_admin`."""

from __future__ import annotations

import dataclasses
import time
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import AuthenticatedUser, require_admin, tenant_db_session
from apps.api.errors import ApiError
from core.analyzer.status import latest_analysis_status
from core.channels.mcp import execute as mcp_execute
from core.channels.mcp import generator
from core.channels.mcp.calls import CallStatus, record_call
from core.channels.mcp.knowledge import load_knowledge_map
from core.channels.mcp.synthesize import synthesize_tools
from core.channels.mcp.token import generate_token, hash_token
from core.channels.mcp.tool_spec import (
    ToolEffects,
    ToolSpec,
    WriteStep,
    normalize_params_schema,
    tool_spec_from_scope_entry,
)
from core.channels.mcp.webhooks import (
    ToolWebhookIn,
    ToolWebhookOut,
    WebhookSecretRequired,
    enqueue_deliveries,
    outcome_response_payload,
    remove_webhook,
    set_webhook,
    webhook_out,
)
from core.channels.mcp.write_tool import validate_write_tool
from core.channels.models import ChannelEndpoint, McpCall
from core.common.audit import record_audit
from core.common.db import get_session_factory
from core.common.secrets import get_secrets_store
from core.common.settings import get_settings
from core.common.tenancy import get_tenant_id, tenant_select
from core.connectors.base import SchemaSnapshot, TableSnapshot
from core.db_gateway import gateway
from core.db_gateway.gateway import ConnectionNotFound
from core.db_gateway.validator import SqlRejected, validate_sql
from core.llm_gateway import get_gateway

router = APIRouter(
    prefix="/v1/mcp-endpoints", tags=["mcp-endpoints"], dependencies=[Depends(require_admin)]
)

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]
UserDep = Annotated[AuthenticatedUser, Depends(require_admin)]

MAX_RATE_LIMIT_PER_MIN = 6_000


class EndpointNotFound(LookupError):
    pass


# ---- Schemas --------------------------------------------------------------------------------


class ToolIn(BaseModel):
    """A hand-written, suggestion-derived, or drafted (SPEC-017) tool, as given to
    `POST /v1/mcp-endpoints` or `PATCH /v1/mcp-endpoints/{id}`. `kind` defaults to `"write"` so
    every existing caller that omits it keeps its exact previous behavior (SPEC-017 R4)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    kind: Literal["read", "write"] = "write"
    #: A single statement; or leave empty and give `steps` (SPEC-022 R1) - exactly one of the two.
    sql: str = ""
    steps: list[WriteStep] = Field(default_factory=list)
    params_schema: dict[str, Any] = Field(default_factory=dict)
    columns: list[str] = Field(default_factory=list)
    write_policy: str = "always"

    @model_validator(mode="after")
    def _sql_xor_steps(self) -> ToolIn:
        if bool(self.sql) == bool(self.steps):
            raise ValueError("give exactly one of sql or steps")
        if self.steps and (self.kind != "write" or len(self.steps) < 2):
            raise ValueError("steps needs a write tool with at least 2 statements; use sql")
        return self


class McpEndpointCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: str
    name: str = Field(min_length=1, max_length=100)
    tables: list[str] = Field(min_length=1)
    tools: list[ToolIn] = Field(default_factory=list)
    include_query_tool: bool = False
    acknowledge_write_tools: bool = False
    acknowledge_delete_tools: bool | None = None
    rate_limit_per_min: int | None = Field(default=None, ge=1, le=MAX_RATE_LIMIT_PER_MIN)


class ToolOut(BaseModel):
    name: str
    description: str
    kind: str
    tables: list[str]
    max_rows: int
    columns: list[str]
    write_policy: str
    enabled: bool
    params_schema: dict[str, Any]
    sql: str
    steps: list[WriteStep] = Field(default_factory=list)
    effects: ToolEffects | None = None
    warnings: list[str] = Field(default_factory=list)
    webhook: ToolWebhookOut | None = None


class McpEndpointOut(BaseModel):
    id: str
    connection_id: str
    name: str
    enabled: bool
    url: str
    rate_limit_per_min: int
    read_tool_count: int
    write_tool_count: int
    created_at: datetime
    webhook: ToolWebhookOut | None = None

    @classmethod
    def from_model(cls, endpoint: ChannelEndpoint, *, public_url: str) -> McpEndpointOut:
        scope = endpoint.scope
        tools = scope.get("tools", [])
        return cls(
            id=endpoint.id,
            connection_id=endpoint.connection_id,
            name=scope.get("name", ""),
            enabled=endpoint.enabled,
            url=f"{public_url}/mcp/{endpoint.id}",
            rate_limit_per_min=scope.get(
                "rate_limit_per_min", get_settings().mcp_rate_limit_per_min
            ),
            read_tool_count=sum(1 for t in tools if t.get("kind") == "read"),
            write_tool_count=sum(1 for t in tools if t.get("kind") == "write"),
            created_at=endpoint.created_at,
            webhook=webhook_out(endpoint, tool_name=None),
        )


class McpEndpointDetailOut(McpEndpointOut):
    tools: list[ToolOut]


class McpEndpointCreateResponse(McpEndpointDetailOut):
    token: str


class McpEndpointListOut(BaseModel):
    endpoints: list[McpEndpointOut]


class McpEndpointPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    rate_limit_per_min: int | None = Field(default=None, ge=1, le=MAX_RATE_LIMIT_PER_MIN)
    tool_descriptions: dict[str, str] | None = None
    tool_enabled: dict[str, bool] | None = None
    tools: list[ToolIn] | None = None
    #: Names of existing tools to drop from this endpoint entirely (SPEC-017 R9) - distinct from
    #: `tool_enabled`, which only disables a tool without removing it from the endpoint's scope.
    remove_tools: list[str] | None = None
    #: Required `true` to add a tool that deletes rows (SPEC-022 R8).
    acknowledge_delete_tools: bool | None = None


class RotateTokenResponse(BaseModel):
    token: str


class McpCallOut(BaseModel):
    id: str
    tool: str
    source: str
    status: str
    duration_ms: int
    row_count: int | None
    error_code: str | None
    created_at: datetime

    @classmethod
    def from_model(cls, call: McpCall) -> McpCallOut:
        return cls(
            id=call.id,
            tool=call.tool,
            source=call.source,
            status=call.status,
            duration_ms=call.duration_ms,
            row_count=call.row_count,
            error_code=call.error_code,
            created_at=call.created_at,
        )


class McpCallListOut(BaseModel):
    calls: list[McpCallOut]
    next_before_id: str | None = None


class TestCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class WriteStepOut(BaseModel):
    index: int
    node_id: str
    status: str
    affected_rows: int | None = None


class TestCallResponse(BaseModel):
    status: str
    rows: list[list[Any]] | None = None
    columns: list[str] | None = None
    row_count: int | None = None
    truncated: bool | None = None
    run_id: str | None = None
    approval_id: str | None = None
    affected_rows: int | None = None
    message: str | None = None
    error_code: str | None = None
    steps: list[WriteStepOut] | None = None
    duration_ms: int = 0


class DraftToolsRequest(BaseModel):
    """`POST /v1/mcp-endpoints/draft-tools` (SPEC-017 R1): no database write."""

    model_config = ConfigDict(extra="forbid")

    connection_id: str
    tables: list[str] | None = None
    prompt: str
    existing_endpoint_id: str | None = None


class FailedDraftOut(BaseModel):
    intent: str
    error: str


class DraftToolsResponse(BaseModel):
    tools: list[ToolOut]
    tables_used: list[str]
    failed: list[FailedDraftOut]
    #: Existing tool names the model proposed removing (validated to actually exist).
    deletions: list[str] = Field(default_factory=list)
    #: The model's own free-text note - set whenever it has something to say beyond the
    #: tools/failed lists (e.g. why part of the request couldn't be done). Empty if nothing to say.
    message: str = ""


# ---- Helpers ---------------------------------------------------------------------------------


async def _get_endpoint_or_404(session: AsyncSession, endpoint_id: str) -> ChannelEndpoint:
    result = await session.execute(
        tenant_select(ChannelEndpoint).where(ChannelEndpoint.id == endpoint_id)
    )
    endpoint = result.scalars().first()
    if endpoint is None:
        raise ApiError(404, "not_found", f"MCP endpoint {endpoint_id!r} not found")
    return endpoint


_ANALYSIS_IN_PROGRESS = frozenset({"queued", "running", "waiting_approval"})


async def _require_analysis(session: AsyncSession, connection_id: str) -> None:
    """SPEC-018 R5: new tool generation needs a `succeeded` analysis run when the operator flag is
    on. Only create/draft call this; PATCH on an existing endpoint is deliberately not gated."""
    if not get_settings().require_connection_analysis:
        return
    status = await latest_analysis_status(session, connection_id)
    if status == "succeeded":
        return
    if status in _ANALYSIS_IN_PROGRESS:
        raise ApiError(
            422,
            "analysis_in_progress",
            "This connection is being analyzed. Wait for the analysis to finish, then try again.",
        )
    raise ApiError(
        422,
        "analysis_required",
        "This connection has not been analyzed yet (no analysis is running). "
        "Analyze the connection first, then try again.",
    )


def _tool_specs_from_scope(endpoint: ChannelEndpoint) -> list[ToolSpec]:
    return [tool_spec_from_scope_entry(t) for t in endpoint.scope.get("tools", [])]


def _validate_and_build_tool(
    tool_in: ToolIn,
    *,
    allowed_tables: frozenset[str],
    writable_tables: dict[str, tuple[str, ...]],
    tables_by_name: dict[str, TableSnapshot],
    acknowledge_delete: bool,
) -> ToolSpec:
    """The one validate-then-construct path every hand-written/drafted `ToolIn` goes through
    (SPEC-017 R2/R5): a read tool's `sql` through `validate_sql`, a write tool's through
    `validate_write_tool` (SPEC-022: one or more statements, DELETE allowed), which wraps the
    `core/db_gateway/validator.py` functions - never bypassed.
    Raises `SqlRejected` on failure; `allowed_tables` doubles as `validate_sql`'s `allowed_tables`
    and the write validator's `readable_tables` (both "every table this tool may read")."""
    params_schema = normalize_params_schema(tool_in.params_schema)
    effects: ToolEffects | None = None
    if tool_in.kind == "read":
        params: dict[str, object] = {k: None for k in tool_in.params_schema.get("properties", {})}
        validate_sql(tool_in.sql, allowed_tables=allowed_tables, params=params)
    else:
        effects = validate_write_tool(
            sql=tool_in.sql,
            steps=tool_in.steps,
            params_schema=params_schema,
            writable_tables=writable_tables,
            readable_tables=allowed_tables,
            tables_by_name=tables_by_name,
            max_steps=get_settings().mcp_max_write_steps,
        ).effects
        if "delete" in effects.kinds and not acknowledge_delete:
            raise ApiError(
                422,
                "acknowledgment_required",
                "set acknowledge_delete_tools to add tools that delete rows",
            )
    return ToolSpec(
        name=tool_in.name,
        description=tool_in.description,
        kind=tool_in.kind,
        sql=tool_in.sql,
        steps=tuple(tool_in.steps),
        effects=effects,
        params_schema=params_schema,
        tables=tuple(allowed_tables),
        columns=tuple(tool_in.columns),
        write_policy=tool_in.write_policy,
    )


# ---- Routes ----------------------------------------------------------------------------------


@router.post(
    "", response_model=McpEndpointCreateResponse, status_code=201, name="create_mcp_endpoint"
)
async def create_mcp_endpoint_route(
    body: McpEndpointCreateRequest, session: SessionDep, user: UserDep
) -> McpEndpointCreateResponse:
    settings = get_settings()
    secrets = get_secrets_store()
    try:
        connection = await gateway.get_connection(session, body.connection_id)
    except ConnectionNotFound as exc:
        raise ApiError(404, "not_found", f"connection {body.connection_id!r} not found") from exc
    await _require_analysis(session, connection.id)

    snapshot_row = await gateway.get_latest_schema_snapshot(session, connection.id)
    if snapshot_row is None:
        snapshot_row = await gateway.create_schema_snapshot(session, secrets, connection)
    snapshot = SchemaSnapshot.model_validate(snapshot_row.snapshot)
    tables_by_name = {t.qualified_name: t for t in snapshot.tables}

    for table_name in body.tables:
        if table_name not in tables_by_name:
            raise ApiError(422, "unknown_table", f"table {table_name!r} is not in this connection")
    allowed_tables = frozenset(body.tables)

    knowledge_map = await load_knowledge_map(session, connection.id, snapshot_row.id)

    generated: list[ToolSpec] = []
    warnings_by_tool: dict[str, tuple[str, ...]] = {}
    for table_name in body.tables:
        for generated_tool in generator.generate_tools_for_table(
            tables_by_name[table_name], knowledge_map=knowledge_map
        ):
            generated.append(generated_tool.spec)
            if generated_tool.warnings:
                warnings_by_tool[generated_tool.spec.name] = generated_tool.warnings

    if body.include_query_tool:
        generated.append(generator.build_query_tool(tuple(body.tables)))

    input_tools: list[ToolSpec] = []
    if body.tools:
        has_write_tool = any(t.kind == "write" for t in body.tools)
        if has_write_tool:
            if not body.acknowledge_write_tools:
                raise ApiError(
                    422,
                    "acknowledgment_required",
                    "set acknowledge_write_tools to add write tools",
                )
            if connection.write_secret_ref is None:
                raise ApiError(
                    422, "no_write_login", "this connection has no write login configured"
                )
        writable_tables = {
            t.qualified_name: (t.primary_key.columns if t.primary_key else ())
            for t in snapshot.tables
            if t.qualified_name in allowed_tables
        }
        readable_tables = snapshot.allowed_tables & allowed_tables
        for tool_in in body.tools:
            try:
                input_tools.append(
                    _validate_and_build_tool(
                        tool_in,
                        allowed_tables=readable_tables,
                        writable_tables=writable_tables,
                        tables_by_name=tables_by_name,
                        acknowledge_delete=bool(body.acknowledge_delete_tools),
                    )
                )
            except SqlRejected as exc:
                raise ApiError(422, exc.code, f"tool {tool_in.name!r}: {exc.message}") from exc
        if has_write_tool:
            input_tools.append(generator.build_write_status_tool())

    all_tools = generated + input_tools
    token = generate_token()
    endpoint = ChannelEndpoint(
        id=_new_endpoint_id(),
        tenant_id=get_tenant_id(),
        project_id=connection.project_id,
        connection_id=connection.id,
        type="mcp",
        scope={
            "name": body.name,
            "tables": body.tables,
            "tools": [
                {**t.model_dump(mode="json"), "warnings": list(warnings_by_tool.get(t.name, ()))}
                for t in all_tools
            ],
            "include_query_tool": body.include_query_tool,
            "rate_limit_per_min": body.rate_limit_per_min or settings.mcp_rate_limit_per_min,
        },
        token_hash=hash_token(token),
        enabled=True,
    )
    session.add(endpoint)
    await session.flush()
    await record_audit(
        session,
        actor=user.id,
        action="mcp_endpoint.create",
        subject_type="channel_endpoint",
        subject_id=endpoint.id,
        details={"connection_id": connection.id, "tables": body.tables},
    )
    out = McpEndpointOut.from_model(endpoint, public_url=settings.mcp_public_url)
    return McpEndpointCreateResponse(
        **out.model_dump(),
        tools=[_tool_out(t, endpoint) for t in all_tools],
        token=token,
    )


def _tool_out(tool: ToolSpec, endpoint: ChannelEndpoint) -> ToolOut:
    stored: dict[str, Any] = next(
        (t for t in endpoint.scope.get("tools", []) if t.get("name") == tool.name), {}
    )
    return ToolOut(
        name=tool.name,
        description=tool.description,
        kind=tool.kind,
        tables=list(tool.tables),
        max_rows=tool.max_rows,
        columns=list(tool.columns),
        write_policy=tool.write_policy,
        enabled=tool.enabled,
        params_schema=tool.params_schema,
        sql=tool.sql,
        steps=list(tool.steps),
        effects=tool.effects,
        warnings=list(stored.get("warnings", [])),
        webhook=webhook_out(endpoint, tool_name=tool.name),
    )


def _new_endpoint_id() -> str:
    from core.common.ids import new_id

    return new_id("ep")


@router.get("", response_model=McpEndpointListOut)
async def list_mcp_endpoints_route(session: SessionDep) -> McpEndpointListOut:
    settings = get_settings()
    result = await session.execute(
        tenant_select(ChannelEndpoint).order_by(ChannelEndpoint.created_at.desc())
    )
    endpoints = result.scalars().all()
    return McpEndpointListOut(
        endpoints=[
            McpEndpointOut.from_model(e, public_url=settings.mcp_public_url) for e in endpoints
        ]
    )


@router.get("/{endpoint_id}", response_model=McpEndpointDetailOut)
async def get_mcp_endpoint_route(endpoint_id: str, session: SessionDep) -> McpEndpointDetailOut:
    settings = get_settings()
    endpoint = await _get_endpoint_or_404(session, endpoint_id)
    tools = _tool_specs_from_scope(endpoint)
    out = McpEndpointOut.from_model(endpoint, public_url=settings.mcp_public_url)
    return McpEndpointDetailOut(**out.model_dump(), tools=[_tool_out(t, endpoint) for t in tools])


@router.patch("/{endpoint_id}", response_model=McpEndpointDetailOut)
async def patch_mcp_endpoint_route(
    endpoint_id: str, body: McpEndpointPatchRequest, session: SessionDep, user: UserDep
) -> McpEndpointDetailOut:
    settings = get_settings()
    endpoint = await _get_endpoint_or_404(session, endpoint_id)
    scope = dict(endpoint.scope)
    tools = list(scope.get("tools", []))

    if body.remove_tools:
        remove = frozenset(body.remove_tools)
        tools = [t for t in tools if t["name"] not in remove]

    if body.enabled is not None:
        endpoint.enabled = body.enabled
    if body.rate_limit_per_min is not None:
        scope["rate_limit_per_min"] = body.rate_limit_per_min
    if body.tool_descriptions:
        for tool in tools:
            if tool["name"] in body.tool_descriptions:
                tool["description"] = body.tool_descriptions[tool["name"]]
    if body.tool_enabled:
        for tool in tools:
            if tool["name"] in body.tool_enabled:
                tool["enabled"] = body.tool_enabled[tool["name"]]
    if body.tools is not None:
        # R5: a tool may only be validated against this endpoint's own already-declared `tables`
        # scope (read from the endpoint row, never from the request) -- broadening scope is out of
        # scope for this spec; a tool naming a table outside it is rejected, not silently granted.
        connection = await gateway.get_connection(session, endpoint.connection_id)
        snapshot_row = await gateway.get_latest_schema_snapshot(session, connection.id)
        if snapshot_row is None:
            snapshot_row = await gateway.create_schema_snapshot(
                session, get_secrets_store(), connection
            )
        snapshot = SchemaSnapshot.model_validate(snapshot_row.snapshot)
        endpoint_tables = frozenset(scope.get("tables", []))
        allowed_tables = snapshot.allowed_tables & endpoint_tables
        writable_tables = {
            t.qualified_name: (t.primary_key.columns if t.primary_key else ())
            for t in snapshot.tables
            if t.qualified_name in allowed_tables
        }
        by_name = {t["name"]: i for i, t in enumerate(tools)}
        for tool_in in body.tools:
            try:
                spec = _validate_and_build_tool(
                    tool_in,
                    allowed_tables=allowed_tables,
                    writable_tables=writable_tables,
                    tables_by_name={t.qualified_name: t for t in snapshot.tables},
                    acknowledge_delete=bool(body.acknowledge_delete_tools),
                )
            except SqlRejected as exc:
                raise ApiError(422, exc.code, f"tool {tool_in.name!r}: {exc.message}") from exc
            dumped = {**spec.model_dump(mode="json"), "warnings": []}
            if spec.name in by_name:
                tools[by_name[spec.name]] = dumped
            else:
                by_name[spec.name] = len(tools)
                tools.append(dumped)
    scope["tools"] = tools
    endpoint.scope = scope
    await session.flush()
    await record_audit(
        session,
        actor=user.id,
        action="mcp_endpoint.update",
        subject_type="channel_endpoint",
        subject_id=endpoint.id,
        details={"changes": body.model_dump(exclude_none=True)},
    )
    out = McpEndpointOut.from_model(endpoint, public_url=settings.mcp_public_url)
    return McpEndpointDetailOut(
        **out.model_dump(),
        tools=[_tool_out(t, endpoint) for t in _tool_specs_from_scope(endpoint)],
    )


@router.delete("/{endpoint_id}", status_code=204)
async def delete_mcp_endpoint_route(endpoint_id: str, session: SessionDep, user: UserDep) -> None:
    endpoint = await _get_endpoint_or_404(session, endpoint_id)
    await session.delete(endpoint)
    await session.flush()
    await record_audit(
        session,
        actor=user.id,
        action="mcp_endpoint.delete",
        subject_type="channel_endpoint",
        subject_id=endpoint_id,
        details={},
    )


@router.post("/{endpoint_id}/rotate-token", response_model=RotateTokenResponse)
async def rotate_mcp_endpoint_token_route(
    endpoint_id: str, session: SessionDep, user: UserDep
) -> RotateTokenResponse:
    endpoint = await _get_endpoint_or_404(session, endpoint_id)
    token = generate_token()
    endpoint.token_hash = hash_token(token)
    await session.flush()
    await record_audit(
        session,
        actor=user.id,
        action="mcp_endpoint.rotate_token",
        subject_type="channel_endpoint",
        subject_id=endpoint_id,
        details={},
    )
    return RotateTokenResponse(token=token)


@router.put("/{endpoint_id}/webhook", response_model=McpEndpointDetailOut)
async def set_endpoint_webhook_route(
    endpoint_id: str, body: ToolWebhookIn, session: SessionDep, user: UserDep
) -> McpEndpointDetailOut:
    """SPEC-019 R2: the endpoint-level webhook, fired for every tool call on this endpoint."""
    endpoint = await _get_endpoint_or_404(session, endpoint_id)
    try:
        await set_webhook(session, get_secrets_store(), endpoint, tool_name=None, config=body)
    except WebhookSecretRequired as exc:
        raise ApiError(422, "secret_required", str(exc)) from exc
    await record_audit(
        session,
        actor=user.id,
        action="mcp_endpoint.set_webhook",
        subject_type="channel_endpoint",
        subject_id=endpoint.id,
        details={"scope": "endpoint"},
    )
    return await get_mcp_endpoint_route(endpoint_id, session)


@router.delete("/{endpoint_id}/webhook", response_model=McpEndpointDetailOut)
async def remove_endpoint_webhook_route(
    endpoint_id: str, session: SessionDep, user: UserDep
) -> McpEndpointDetailOut:
    endpoint = await _get_endpoint_or_404(session, endpoint_id)
    await remove_webhook(session, get_secrets_store(), endpoint, tool_name=None)
    await record_audit(
        session,
        actor=user.id,
        action="mcp_endpoint.remove_webhook",
        subject_type="channel_endpoint",
        subject_id=endpoint.id,
        details={"scope": "endpoint"},
    )
    return await get_mcp_endpoint_route(endpoint_id, session)


@router.put("/{endpoint_id}/tools/{tool_name}/webhook", response_model=McpEndpointDetailOut)
async def set_tool_webhook_route(
    endpoint_id: str, tool_name: str, body: ToolWebhookIn, session: SessionDep, user: UserDep
) -> McpEndpointDetailOut:
    """SPEC-019 R2: a webhook scoped to one tool, independent of the endpoint-level one."""
    endpoint = await _get_endpoint_or_404(session, endpoint_id)
    if tool_name not in {t["name"] for t in endpoint.scope.get("tools", [])}:
        raise ApiError(404, "not_found", f"tool {tool_name!r} not found on this endpoint")
    try:
        await set_webhook(session, get_secrets_store(), endpoint, tool_name=tool_name, config=body)
    except WebhookSecretRequired as exc:
        raise ApiError(422, "secret_required", str(exc)) from exc
    await record_audit(
        session,
        actor=user.id,
        action="mcp_endpoint.set_webhook",
        subject_type="channel_endpoint",
        subject_id=endpoint.id,
        details={"scope": "tool", "tool": tool_name},
    )
    return await get_mcp_endpoint_route(endpoint_id, session)


@router.delete("/{endpoint_id}/tools/{tool_name}/webhook", response_model=McpEndpointDetailOut)
async def remove_tool_webhook_route(
    endpoint_id: str, tool_name: str, session: SessionDep, user: UserDep
) -> McpEndpointDetailOut:
    endpoint = await _get_endpoint_or_404(session, endpoint_id)
    await remove_webhook(session, get_secrets_store(), endpoint, tool_name=tool_name)
    await record_audit(
        session,
        actor=user.id,
        action="mcp_endpoint.remove_webhook",
        subject_type="channel_endpoint",
        subject_id=endpoint.id,
        details={"scope": "tool", "tool": tool_name},
    )
    return await get_mcp_endpoint_route(endpoint_id, session)


@router.get("/{endpoint_id}/calls", response_model=McpCallListOut)
async def list_mcp_calls_route(
    endpoint_id: str, session: SessionDep, before_id: str | None = None, limit: int = 50
) -> McpCallListOut:
    await _get_endpoint_or_404(session, endpoint_id)
    stmt = tenant_select(McpCall).where(McpCall.endpoint_id == endpoint_id)
    if before_id is not None:
        cursor = await session.get(McpCall, before_id)
        if cursor is not None:
            stmt = stmt.where(McpCall.created_at < cursor.created_at)
    stmt = stmt.order_by(McpCall.created_at.desc(), McpCall.id.desc()).limit(limit)
    calls = (await session.execute(stmt)).scalars().all()
    next_before_id = calls[-1].id if len(calls) == limit else None
    return McpCallListOut(
        calls=[McpCallOut.from_model(c) for c in calls], next_before_id=next_before_id
    )


@router.post("/{endpoint_id}/test-call", response_model=TestCallResponse)
async def test_call_mcp_endpoint_route(
    endpoint_id: str, body: TestCallRequest, session: SessionDep, user: UserDep
) -> TestCallResponse:
    settings = get_settings()
    endpoint = await _get_endpoint_or_404(session, endpoint_id)
    tools = {t.name: t for t in _tool_specs_from_scope(endpoint)}
    tool = tools.get(body.tool)
    if tool is None or not tool.enabled:
        raise ApiError(404, "not_found", f"tool {body.tool!r} not found on this endpoint")

    connection = await gateway.get_connection(session, endpoint.connection_id)
    secrets = get_secrets_store()
    session_factory = get_session_factory()
    started = time.monotonic()
    outcome = await mcp_execute.dispatch_tool_call(
        session,
        session_factory,
        secrets,
        settings,
        connection,
        endpoint_id=endpoint_id,
        tool=tool,
        arguments=body.arguments,
    )
    duration_ms = int((time.monotonic() - started) * 1000)
    call_status: CallStatus = "ok" if outcome.status == "processing" else outcome.status
    call = await record_call(
        session,
        endpoint_id=endpoint_id,
        tool=tool.name,
        source="ui",
        status=call_status,
        duration_ms=duration_ms,
        row_count=outcome.row_count,
        error_code=outcome.error_code,
        arguments=body.arguments,
    )
    await enqueue_deliveries(
        session,
        endpoint,
        mcp_call_id=call.id,
        tool_name=tool.name,
        status=call_status,
        duration_ms=duration_ms,
        row_count=outcome.row_count,
        request=body.arguments,
        response=outcome_response_payload(outcome),
    )
    return TestCallResponse(
        status=outcome.status,
        rows=outcome.rows,
        columns=list(outcome.columns) if outcome.columns is not None else None,
        row_count=outcome.row_count,
        truncated=outcome.truncated,
        run_id=outcome.run_id,
        approval_id=outcome.approval_id,
        affected_rows=outcome.affected_rows,
        message=outcome.message,
        error_code=outcome.error_code,
        steps=[WriteStepOut(**dataclasses.asdict(s)) for s in outcome.steps] or None,
        duration_ms=duration_ms,
    )


def _draft_tool_out(generated: generator.GeneratedTool) -> ToolOut:
    tool = generated.spec
    return ToolOut(
        name=tool.name,
        description=tool.description,
        kind=tool.kind,
        tables=list(tool.tables),
        max_rows=tool.max_rows,
        columns=list(tool.columns),
        write_policy=tool.write_policy,
        enabled=tool.enabled,
        params_schema=tool.params_schema,
        sql=tool.sql,
        steps=list(tool.steps),
        effects=tool.effects,
        warnings=list(generated.warnings),
    )


@router.post("/draft-tools", response_model=DraftToolsResponse)
async def draft_mcp_tools_route(
    body: DraftToolsRequest, session: SessionDep, user: UserDep
) -> DraftToolsResponse:
    """SPEC-017 R1: no database write, no audit row -- drafts are reviewed and only ever applied
    through the existing, unchanged `POST /v1/mcp-endpoints` (R4) or `PATCH .../{id}` (R5)."""
    try:
        connection = await gateway.get_connection(session, body.connection_id)
    except ConnectionNotFound as exc:
        raise ApiError(404, "not_found", f"connection {body.connection_id!r} not found") from exc
    await _require_analysis(session, connection.id)

    existing_endpoint: ChannelEndpoint | None = None
    if body.existing_endpoint_id is not None:
        existing_endpoint = await _get_endpoint_or_404(session, body.existing_endpoint_id)

    result = await synthesize_tools(
        session,
        get_gateway(),
        connection=connection,
        prompt=body.prompt,
        tenant_id=get_tenant_id(),
        tables=body.tables,
        existing_endpoint=existing_endpoint,
    )
    return DraftToolsResponse(
        tools=[_draft_tool_out(t) for t in result.tools],
        tables_used=result.tables_used,
        failed=[FailedDraftOut(intent=f.intent, error=f.error) for f in result.failed],
        deletions=result.deletions,
        message=result.message,
    )


__all__ = ["router"]
