"""Per-endpoint MCP server construction and request dispatch (SPEC-013 R5/R6/R7/R8).

One `mcp.server.lowlevel.Server` + `StreamableHTTPSessionManager` pair is built per enabled
endpoint and cached by `endpoint_id`, invalidated when the endpoint's `updated_at` changes (a
tool was added, edited or toggled) - rebuilding on every request would drop the session state a
Streamable HTTP client's long-lived connection depends on. Bearer-token auth, host/origin
checks (DNS-rebinding protection, via the SDK's own `TransportSecuritySettings`), rate limiting
and the per-call `mcp_calls` row all happen here, in front of the session manager, since none of
that is the MCP SDK's concern.
"""

from __future__ import annotations

import dataclasses
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import select
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

from core.channels.mcp import execute as mcp_execute
from core.channels.mcp.calls import CallStatus, record_call
from core.channels.mcp.rate_limit import (
    ConcurrencyLimitReached,
    RateLimited,
    check_rate_limit,
    concurrency_slot,
)
from core.channels.mcp.token import token_matches
from core.channels.mcp.tool_spec import ToolSpec, tool_spec_from_scope_entry
from core.channels.mcp.webhooks import enqueue_deliveries, outcome_response_payload
from core.channels.models import ChannelEndpoint
from core.common.db import get_session_factory
from core.common.redis import get_redis
from core.common.secrets import get_secrets_store
from core.common.settings import get_settings
from core.common.tenancy import tenant_context
from core.db_gateway.gateway import get_connection

CONCURRENCY_CAP = 5


@dataclass
class _CachedApp:
    asgi_app: StreamableHTTPASGIApp
    stack: AsyncExitStack
    tools_version: str
    tools: tuple[ToolSpec, ...]


_CACHE: dict[str, _CachedApp] = {}


def _allowed_hosts_and_origins() -> tuple[list[str], list[str]]:
    hosts = [h.strip() for h in get_settings().mcp_allowed_hosts.split(",") if h.strip()]
    allowed_hosts = [f"{h}:*" for h in hosts] + hosts
    allowed_origins = [f"http://{h}:*" for h in hosts] + [f"https://{h}:*" for h in hosts]
    return allowed_hosts, allowed_origins


def _build_tool_types(tools: tuple[ToolSpec, ...]) -> list[types.Tool]:
    return [
        types.Tool(
            name=t.name,
            description=f"{t.description} {mcp_execute.effects_summary(t.effects)}".strip(),
            input_schema=t.params_schema,
        )
        for t in tools
        if t.enabled
    ]


async def _handle_call(
    endpoint_id: str, name: str, arguments: dict[str, object]
) -> types.CallToolResult:
    cached = _CACHE.get(endpoint_id)
    tools = {t.name: t for t in (cached.tools if cached else ())}
    tool = tools.get(name)
    if tool is None or not tool.enabled:
        return types.CallToolResult(
            is_error=True, content=[types.TextContent(type="text", text=f"unknown tool: {name}")]
        )

    settings = get_settings()
    secrets = get_secrets_store()
    session_factory = get_session_factory()
    redis = get_redis()
    started = time.monotonic()
    status: CallStatus = "ok"
    error_code: str | None = None
    outcome: mcp_execute.ToolCallOutcome | None = None

    async with session_factory() as session:
        endpoint = await session.get(ChannelEndpoint, endpoint_id)
        if endpoint is None:
            return types.CallToolResult(
                is_error=True, content=[types.TextContent(type="text", text="endpoint not found")]
            )
        with tenant_context(endpoint.tenant_id):
            rate_limit_per_min = endpoint.scope.get(
                "rate_limit_per_min", settings.mcp_rate_limit_per_min
            )
            try:
                await check_rate_limit(
                    redis, endpoint_id=endpoint_id, limit_per_min=rate_limit_per_min, burst=20
                )
            except RateLimited as exc:
                status = "rate_limited"
                await record_call(
                    session,
                    endpoint_id=endpoint_id,
                    tool=name,
                    source="mcp",
                    status=status,
                    duration_ms=0,
                    row_count=None,
                    error_code="rate_limited",
                    arguments=arguments,
                )
                await session.commit()
                return types.CallToolResult(
                    is_error=True, content=[types.TextContent(type="text", text=str(exc))]
                )

            try:
                async with concurrency_slot(
                    redis, endpoint_id=endpoint_id, concurrency_cap=CONCURRENCY_CAP
                ):
                    connection = await get_connection(session, endpoint.connection_id)
                    outcome = await mcp_execute.dispatch_tool_call(
                        session,
                        session_factory,
                        secrets,
                        settings,
                        connection,
                        endpoint_id=endpoint_id,
                        tool=tool,
                        arguments=arguments,
                    )
            except ConcurrencyLimitReached as exc:
                status = "rate_limited"
                error_code = "busy"
                await record_call(
                    session,
                    endpoint_id=endpoint_id,
                    tool=name,
                    source="mcp",
                    status=status,
                    duration_ms=0,
                    row_count=None,
                    error_code=error_code,
                    arguments=arguments,
                )
                await session.commit()
                return types.CallToolResult(
                    is_error=True, content=[types.TextContent(type="text", text=str(exc))]
                )

            status = "ok" if outcome.status == "processing" else outcome.status
            error_code = outcome.error_code
            duration_ms = int((time.monotonic() - started) * 1000)
            call = await record_call(
                session,
                endpoint_id=endpoint_id,
                tool=name,
                source="mcp",
                status=status,
                duration_ms=duration_ms,
                row_count=outcome.row_count,
                error_code=error_code,
                arguments=arguments,
            )
            await enqueue_deliveries(
                session,
                endpoint,
                mcp_call_id=call.id,
                tool_name=name,
                status=status,
                duration_ms=duration_ms,
                row_count=outcome.row_count,
                request=arguments,
                response=outcome_response_payload(outcome),
            )
            await session.commit()

    if outcome.status in ("error", "blocked", "rate_limited"):
        error_content: dict[str, object] = {"error_code": outcome.error_code}
        if outcome.steps:
            error_content["steps"] = [dataclasses.asdict(s) for s in outcome.steps]
        return types.CallToolResult(
            is_error=True,
            content=[types.TextContent(type="text", text=outcome.message or outcome.status)],
            structured_content=error_content,
        )
    structured: dict[str, object] = {
        "status": outcome.status,
        "row_count": outcome.row_count,
        "truncated": outcome.truncated,
        "run_id": outcome.run_id,
        "approval_id": outcome.approval_id,
        "affected_rows": outcome.affected_rows,
    }
    if outcome.steps:
        structured["steps"] = [dataclasses.asdict(s) for s in outcome.steps]
    text = outcome.message or f"{outcome.status}: {outcome.row_count or 0} row(s)"
    structured["rows"] = outcome.rows
    structured["columns"] = list(outcome.columns or ())
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        structured_content=structured,
    )


def _build_server(endpoint_id: str, tools: tuple[ToolSpec, ...]) -> Server:
    async def on_list_tools(ctx: object, params: object) -> types.ListToolsResult:
        return types.ListToolsResult(tools=_build_tool_types(tools))

    async def on_call_tool(
        ctx: object, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        return await _handle_call(endpoint_id, params.name, dict(params.arguments or {}))

    return Server(
        name=f"datapilot-mcp-{endpoint_id}",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


async def _get_or_build_app(endpoint: ChannelEndpoint) -> StreamableHTTPASGIApp:
    version = endpoint.updated_at.isoformat()
    cached = _CACHE.get(endpoint.id)
    if cached is not None and cached.tools_version == version:
        return cached.asgi_app

    if cached is not None:
        await cached.stack.aclose()

    tools = tuple(tool_spec_from_scope_entry(t) for t in endpoint.scope.get("tools", []))
    server = _build_server(endpoint.id, tools)
    allowed_hosts, allowed_origins = _allowed_hosts_and_origins()
    manager = StreamableHTTPSessionManager(
        app=server,
        stateless=True,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
        ),
    )
    asgi_app = StreamableHTTPASGIApp(manager)
    stack = AsyncExitStack()
    await stack.enter_async_context(manager.run())
    _CACHE[endpoint.id] = _CachedApp(
        asgi_app=asgi_app, stack=stack, tools_version=version, tools=tools
    )
    return asgi_app


async def mcp_endpoint_app(scope: Scope, receive: Receive, send: Send) -> None:
    """The ASGI app mounted at `/mcp/{endpoint_id}` (R5). Does auth before ever touching the
    session manager: a disabled endpoint or a bad/rotated token returns `401`/`403` without
    revealing which (R5's "without revealing the reason")."""
    assert scope["type"] == "http"
    request = Request(scope, receive=receive)
    endpoint_id = request.path_params["endpoint_id"]

    session_factory = get_session_factory()
    async with session_factory() as session:
        result = await session.execute(
            select(ChannelEndpoint).where(ChannelEndpoint.id == endpoint_id)
        )
        endpoint = result.scalars().first()

    auth_header = request.headers.get("authorization", "")
    token = auth_header.removeprefix("Bearer ").strip() if auth_header.startswith("Bearer ") else ""
    if (
        endpoint is None
        or not endpoint.enabled
        or not token
        or not token_matches(token, token_hash=endpoint.token_hash)
    ):
        response: Response = JSONResponse({"error": "unauthorized"}, status_code=401)
        await response(scope, receive, send)
        return

    asgi_app = await _get_or_build_app(endpoint)
    # Starlette's `Mount("/mcp/{endpoint_id}", app=mcp_endpoint_app)` (apps/mcp/main.py) has
    # already stripped the "/mcp/{endpoint_id}" prefix from `scope["path"]`/`root_path` and
    # populated `scope["path_params"]` by the time this function runs, exactly as if the inner
    # session manager (built with `streamable_http_path="/"`-equivalent routing) had been
    # mounted there directly - so the already-adjusted scope is forwarded as-is.
    await asgi_app(scope, receive, send)


__all__ = ["mcp_endpoint_app"]
