"""The MCP tool call path (SPEC-013 R6/R7): validates arguments, runs a read tool straight
through the DB gateway, or starts (and polls) an internal `mcp_write` engine run for a write
tool. Shared by `apps/mcp` (real MCP client calls) and `apps/api/routes/mcp_endpoints.py`'s
`test-call` (`source='ui'`), so both run exactly the same code path (R4)."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Literal, cast

import jsonschema
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.channels.mcp import generator
from core.channels.mcp.calls import args_hash, record_write_audit
from core.channels.mcp.tool_spec import ToolSpec
from core.common.secrets import SecretsStore
from core.common.settings import Settings
from core.connectors.base import (
    Limits,
    PoolTimeout,
    QueryTimeout,
    QueryTooExpensive,
)
from core.connectors.models import Connection
from core.db_gateway import gateway as db_gateway
from core.db_gateway.gateway import ConnectionCredentialsUnavailable
from core.db_gateway.validator import SqlRejected, validate_sql
from core.engine import service as engine_service
from core.engine.models import Run, Step
from core.policy.approvals import get_approval

ToolErrorCode = Literal[
    "invalid_arguments",
    "query_blocked",
    "query_timeout",
    "rate_limited",
    "credentials_unavailable",
    "internal_error",
]

WRITE_POLL_INTERVAL_S = 0.1


class ToolCallError(Exception):
    def __init__(self, code: ToolErrorCode, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class ReadToolResult:
    rows: list[list[Any]]
    columns: tuple[str, ...]
    row_count: int
    truncated: bool


@dataclass(frozen=True)
class WriteToolResult:
    status: Literal["applied", "pending_approval", "blocked", "processing"]
    run_id: str
    affected_rows: int | None = None
    approval_id: str | None = None
    message: str | None = None
    reasons: tuple[str, ...] = ()


def _validate_arguments(tool: ToolSpec, arguments: dict[str, Any]) -> None:
    try:
        jsonschema.validate(arguments, tool.params_schema)
    except jsonschema.ValidationError as exc:
        raise ToolCallError("invalid_arguments", exc.message) from exc


async def execute_read_tool(
    session: AsyncSession,
    secrets: SecretsStore,
    settings: Settings,
    connection: Connection,
    *,
    tool: ToolSpec,
    arguments: dict[str, Any],
) -> ReadToolResult:
    """R6: the generated `get_/list_/search_` tools and the opt-in `run_read_query`."""
    _validate_arguments(tool, arguments)
    allowed_tables = frozenset(tool.tables)

    if tool.name == generator.RUN_READ_QUERY_TOOL:
        sql_text = str(arguments["sql"])
        params: dict[str, object] = {}
    else:
        sql_text = tool.sql
        # Every declared property is a bound `:name` placeholder in the generated SQL (optional
        # filter columns are rendered as `(:col IS NULL OR ...)`), so a property the caller left
        # out still needs a bound value - `None` - rather than being missing entirely (the
        # validator rejects a param/placeholder mismatch either way).
        properties = cast("dict[str, object]", tool.params_schema.get("properties", {}))
        params = {key: arguments.get(key) for key in properties}

    try:
        validated = validate_sql(sql_text, allowed_tables=allowed_tables, params=params)
    except SqlRejected as exc:
        raise ToolCallError("query_blocked", exc.message) from exc

    try:
        connector = await db_gateway.build_connector(secrets, connection)
    except ConnectionCredentialsUnavailable as exc:
        raise ToolCallError("credentials_unavailable", str(exc)) from exc
    limits = Limits(
        max_rows=tool.max_rows,
        max_plan_cost=settings.db_max_plan_cost,
        max_plan_rows=settings.db_max_plan_rows,
        statement_timeout_ms=settings.mcp_statement_timeout_ms,
    )
    try:
        result = await connector.run_read(validated, limits)
    except QueryTooExpensive as exc:
        raise ToolCallError("query_blocked", str(exc)) from exc
    except QueryTimeout as exc:
        raise ToolCallError("query_timeout", str(exc)) from exc
    except PoolTimeout as exc:
        raise ToolCallError("internal_error", str(exc)) from exc

    columns = tool.columns or tuple(c.name for c in result.columns)
    return ReadToolResult(
        rows=result.rows, columns=columns, row_count=result.row_count, truncated=result.truncated
    )


async def start_write_tool(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    endpoint_id: str,
    tool: ToolSpec,
    arguments: dict[str, Any],
) -> WriteToolResult:
    """R7: starts (or reuses, by idempotency key) an internal `kind='tool'` engine run with one
    `mcp_write` step, then polls up to `MCP_WRITE_WAIT_MS` for a terminal or waiting state."""
    _validate_arguments(tool, arguments)

    idem_key = f"mcp_write:{endpoint_id}:{tool.name}:{args_hash(arguments)}"
    definition = {
        "schema_version": 1,
        "name": f"mcp_write:{tool.name}",
        "trigger": {"type": "manual", "config": {}},
        "nodes": [
            {
                "id": "write",
                "type": "mcp_write",
                "version": 1,
                "config": {
                    "sql": tool.sql,
                    "params": arguments,
                    "allowed_tables": list(tool.tables),
                    "approval": tool.write_policy,
                },
            }
        ],
        "edges": [],
    }
    run = await engine_service.start_run(
        session,
        kind="tool",
        definition=definition,
        mode="live",
        trigger="manual",
        input=arguments,
        idempotency_key=idem_key,
        subject=("mcp_endpoint", endpoint_id),
    )

    deadline = time.monotonic() + settings.mcp_write_wait_ms / 1000
    result = await _poll_run(session_factory, run.id, deadline)
    await record_write_audit(
        session, endpoint_id=endpoint_id, tool=tool.name, run_id=run.id, outcome=result.status
    )
    return result


async def _poll_run(
    session_factory: async_sessionmaker[AsyncSession], run_id: str, deadline: float
) -> WriteToolResult:
    while True:
        async with session_factory() as poll_session:
            run = await poll_session.get(Run, run_id)
            assert run is not None
            if run.status == "succeeded":
                step = (
                    await poll_session.execute(
                        select(Step).where(Step.run_id == run_id, Step.node_id == "write")
                    )
                ).scalars().first()
                output = step.output if step is not None and step.output else {}
                return WriteToolResult(
                    status="applied",
                    run_id=run_id,
                    affected_rows=output.get("affected_rows"),
                )
            if run.status == "failed":
                if run.error_code == "policy_blocked":
                    return WriteToolResult(
                        status="blocked", run_id=run_id, reasons=(run.error or "blocked",)
                    )
                return WriteToolResult(
                    status="blocked", run_id=run_id, message=run.error or run.error_code
                )
            if run.status == "waiting_approval":
                step = (
                    await poll_session.execute(
                        select(Step).where(
                            Step.run_id == run_id, Step.suspend_kind == "approval"
                        )
                    )
                ).scalars().first()
                approval_id = step.suspend_ref if step is not None else None
                return WriteToolResult(
                    status="pending_approval",
                    run_id=run_id,
                    approval_id=approval_id,
                    message="waiting for a human to approve this write in the Datapilot UI",
                )
        if time.monotonic() >= deadline:
            return WriteToolResult(
                status="processing", run_id=run_id, message="still running; call "
                "get_write_status with this run_id"
            )
        await asyncio.sleep(WRITE_POLL_INTERVAL_S)


async def write_status(session: AsyncSession, run_id: str) -> dict[str, Any]:
    """The generated `get_write_status` tool (R7)."""
    run = await session.get(Run, run_id)
    if run is None:
        raise ToolCallError("invalid_arguments", f"unknown run_id {run_id!r}")
    payload: dict[str, Any] = {"run_id": run_id, "status": run.status}
    if run.status == "waiting_approval":
        step = (
            await session.execute(
                select(Step).where(Step.run_id == run_id, Step.suspend_kind == "approval")
            )
        ).scalars().first()
        if step is not None and step.suspend_ref is not None:
            payload["approval_id"] = step.suspend_ref
            approval = await get_approval(session, step.suspend_ref)
            payload["approval_status"] = approval.status
    if run.status == "failed":
        payload["error_code"] = run.error_code
        payload["error"] = run.error
    if run.status == "succeeded":
        step = (
            await session.execute(
                select(Step).where(Step.run_id == run_id, Step.node_id == "write")
            )
        ).scalars().first()
        if step is not None and step.output:
            payload["affected_rows"] = step.output.get("affected_rows")
    return payload


@dataclass(frozen=True)
class ToolCallOutcome:
    """The one result shape both call sites (`apps/mcp`'s real MCP calls and `apps/api/routes/
    mcp_endpoints.py`'s `test-call`) build their own response from (R4: "runs the same code
    path as a real call")."""

    status: Literal["ok", "error", "blocked", "rate_limited", "pending_approval", "processing"]
    rows: list[list[Any]] | None = None
    columns: tuple[str, ...] | None = None
    row_count: int | None = None
    truncated: bool | None = None
    run_id: str | None = None
    approval_id: str | None = None
    affected_rows: int | None = None
    message: str | None = None
    error_code: str | None = None


async def dispatch_tool_call(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    secrets: SecretsStore,
    settings: Settings,
    connection: Connection,
    *,
    endpoint_id: str,
    tool: ToolSpec,
    arguments: dict[str, Any],
) -> ToolCallOutcome:
    try:
        if tool.name == generator.GET_WRITE_STATUS_TOOL:
            run_id = str(arguments.get("run_id", ""))
            payload = await write_status(session, run_id)
            return ToolCallOutcome(
                status="ok",
                run_id=payload.get("run_id"),
                approval_id=payload.get("approval_id"),
                affected_rows=payload.get("affected_rows"),
                message=payload.get("status"),
                error_code=payload.get("error_code"),
            )
        if tool.kind == "read":
            result = await execute_read_tool(
                session, secrets, settings, connection, tool=tool, arguments=arguments
            )
            return ToolCallOutcome(
                status="ok",
                rows=result.rows,
                columns=result.columns,
                row_count=result.row_count,
                truncated=result.truncated,
            )
        write_result = await start_write_tool(
            session,
            session_factory,
            settings,
            endpoint_id=endpoint_id,
            tool=tool,
            arguments=arguments,
        )
        status: Literal["ok", "blocked", "pending_approval", "processing"] = (
            "ok" if write_result.status == "applied" else write_result.status
        )
        return ToolCallOutcome(
            status=status,
            run_id=write_result.run_id,
            approval_id=write_result.approval_id,
            affected_rows=write_result.affected_rows,
            message=write_result.message or (", ".join(write_result.reasons) or None),
        )
    except ToolCallError as exc:
        error_status: Literal["blocked", "error"] = (
            "blocked" if exc.code == "query_blocked" else "error"
        )
        return ToolCallOutcome(status=error_status, error_code=exc.code, message=exc.message)


__all__ = [
    "ToolCallError",
    "ReadToolResult",
    "WriteToolResult",
    "ToolCallOutcome",
    "execute_read_tool",
    "start_write_tool",
    "write_status",
    "dispatch_tool_call",
]
