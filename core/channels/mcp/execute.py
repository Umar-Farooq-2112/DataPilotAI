"""The MCP tool call path (SPEC-013 R6/R7): validates arguments, runs a read tool straight
through the DB gateway, or starts (and polls) an internal `mcp_write` engine run for a write
tool. Shared by `apps/mcp` (real MCP client calls) and `apps/api/routes/mcp_endpoints.py`'s
`test-call` (`source='ui'`), so both run exactly the same code path (R4)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

import jsonschema
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.channels.mcp import generator
from core.channels.mcp.calls import args_hash, record_write_audit
from core.channels.mcp.tool_spec import ToolEffects, ToolSpec
from core.channels.mcp.write_tool import placeholders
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
class WriteStepResult:
    index: int
    node_id: str
    status: str
    affected_rows: int | None


@dataclass(frozen=True)
class StepRow:
    """The slice of an `mcp_write` `Step` row `summarize_write_run` needs."""

    node_id: str
    status: str
    output: dict[str, Any] | None
    suspend_kind: str | None
    suspend_ref: str | None


@dataclass(frozen=True)
class WriteToolResult:
    status: Literal["applied", "pending_approval", "blocked", "processing"]
    run_id: str
    affected_rows: int | None = None
    approval_id: str | None = None
    message: str | None = None
    reasons: tuple[str, ...] = ()
    steps: tuple[WriteStepResult, ...] = ()
    error_code: str | None = None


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


def build_write_run_definition(tool: ToolSpec, arguments: dict[str, Any]) -> dict[str, Any]:
    """R5: one `mcp_write` node per statement (`write` for a single statement, else `write_1..N`
    chained by edges); each multi-statement node gets only the arguments its SQL uses."""
    statements = tool.statements()
    multi = len(statements) > 1
    nodes: list[dict[str, Any]] = []
    for i, stmt in enumerate(statements, start=1):
        config: dict[str, Any] = {
            "sql": stmt.sql,
            "params": (
                {
                    k: arguments[k]
                    for k in placeholders(stmt.sql)
                    if k in arguments and k not in stmt.refs
                }
                if multi
                else arguments
            ),
            "allowed_tables": list(tool.tables),
            "approval": tool.write_policy,
        }
        if stmt.refs:
            config["param_refs"] = {
                name: {"node": f"write_{ref.step}", "column": ref.column}
                for name, ref in stmt.refs.items()
            }
        node_id = f"write_{i}" if multi else "write"
        nodes.append({"id": node_id, "type": "mcp_write", "version": 1, "config": config})
    return {
        "schema_version": 1,
        "name": f"mcp_write:{tool.name}",
        "trigger": {"type": "manual", "config": {}},
        "nodes": nodes,
        "edges": [
            {"from": a["id"], "to": b["id"]} for a, b in zip(nodes, nodes[1:], strict=False)
        ],
    }


def _step_index(node_id: str) -> int:
    tail = node_id.rsplit("_", 1)[-1]
    return int(tail) if tail.isdigit() else 1


def summarize_write_run(
    run_status: str,
    run_error: str | None,
    run_error_code: str | None,
    steps: Sequence[StepRow],
    total_statements: int,
    run_id: str,
) -> WriteToolResult:
    """Maps a run's state to the tool result (R9). A single-statement tool keeps today's shape."""
    multi = total_statements > 1
    rows = sorted(steps, key=lambda r: _step_index(r.node_id))
    results = (
        tuple(
            WriteStepResult(
                _step_index(r.node_id),
                r.node_id,
                r.status,
                (r.output or {}).get("affected_rows") if r.status == "succeeded" else None,
            )
            for r in rows
        )
        if multi
        else ()
    )
    total = sum(r.affected_rows or 0 for r in results)
    # The stopped statement is the first that did not succeed (later ones are never created).
    k = next((_step_index(r.node_id) for r in rows if r.status != "succeeded"), len(rows) + 1)

    if run_status == "succeeded":
        if multi:
            return WriteToolResult("applied", run_id, affected_rows=total, steps=results)
        out = rows[0].output if rows and rows[0].output else {}
        return WriteToolResult("applied", run_id, affected_rows=out.get("affected_rows"))
    if run_status == "failed":
        if not multi:
            if run_error_code == "policy_blocked":
                return WriteToolResult(
                    "blocked", run_id, reasons=(run_error or "blocked",), error_code=run_error_code
                )
            return WriteToolResult(
                "blocked", run_id, message=run_error or run_error_code, error_code=run_error_code
            )
        message = (
            f"statement {k} of {total_statements} was not applied "
            f"({run_error or run_error_code or 'failed'})"
        )
        if k > 1:
            message += (
                f"; statements 1-{k - 1} were applied and were not rolled back - "
                f"undo them from run {run_id}"
            )
        return WriteToolResult(
            "blocked",
            run_id,
            affected_rows=total,
            message=message,
            steps=results,
            error_code=run_error_code,
        )
    if run_status == "waiting_approval":
        approval_id = next((r.suspend_ref for r in rows if r.suspend_kind == "approval"), None)
        message = (
            f"statement {k} of {total_statements} awaits approval in the Datapilot UI"
            if multi
            else "waiting for a human to approve this write in the Datapilot UI"
        )
        return WriteToolResult(
            "pending_approval",
            run_id,
            approval_id=approval_id,
            message=message,
            steps=results,
            affected_rows=total if multi else None,
        )
    return WriteToolResult("processing", run_id, steps=results)


_KIND_WORDS = {"insert": "inserts", "update": "updates", "delete": "deletes"}


def effects_summary(effects: ToolEffects | None) -> str:
    """The `[effects: ...]` suffix appended to an MCP write tool's description (R4)."""
    if effects is None:
        return ""
    n = len(effects.tables_written)
    parts = [
        ", ".join(_KIND_WORDS[k] for k in effects.kinds),
        *(["many rows"] if effects.multi_row else []),
        f"{n} table{'s' if n != 1 else ''}",
        *([f"may cascade into {', '.join(effects.cascades_to)}"] if effects.cascades_to else []),
        f"undo {effects.undo}",
    ]
    return f"[effects: {'; '.join(parts)}]"


async def _load_step_rows(session: AsyncSession, run_id: str) -> list[StepRow]:
    found = (
        await session.execute(
            select(Step).where(Step.run_id == run_id, Step.node_type == "mcp_write")
        )
    ).scalars().all()
    return [
        StepRow(s.node_id, s.status, s.output, s.suspend_kind, s.suspend_ref) for s in found
    ]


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
    definition = build_write_run_definition(tool, arguments)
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
    result = await _poll_run(
        session_factory, run.id, deadline, total_statements=len(tool.statements())
    )
    await record_write_audit(
        session, endpoint_id=endpoint_id, tool=tool.name, run_id=run.id, outcome=result.status
    )
    return result


async def _poll_run(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: str,
    deadline: float,
    *,
    total_statements: int = 1,
) -> WriteToolResult:
    while True:
        async with session_factory() as poll_session:
            run = await poll_session.get(Run, run_id)
            assert run is not None
            result = summarize_write_run(
                run.status,
                run.error,
                run.error_code,
                await _load_step_rows(poll_session, run_id),
                total_statements,
                run_id,
            )
        if result.status != "processing":
            return result
        if time.monotonic() >= deadline:
            return WriteToolResult(
                status="processing",
                run_id=run_id,
                steps=result.steps,
                message="still running; call get_write_status with this run_id",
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
    total = len(run.definition.get("nodes", [])) or 1
    summary = summarize_write_run(
        run.status, run.error, run.error_code, await _load_step_rows(session, run_id), total, run_id
    )
    if run.status == "succeeded" and summary.affected_rows is not None:
        payload["affected_rows"] = summary.affected_rows
    if total > 1:
        payload["affected_rows"] = summary.affected_rows
        payload["steps"] = [
            {"index": s.index, "node_id": s.node_id, "status": s.status,
             "affected_rows": s.affected_rows}
            for s in summary.steps
        ]
        payload["message"] = summary.message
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
    steps: tuple[WriteStepResult, ...] = ()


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
                message=payload.get("message") or payload.get("status"),
                error_code=payload.get("error_code"),
                steps=tuple(WriteStepResult(**s) for s in payload.get("steps", ())),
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
            steps=write_result.steps,
            error_code=write_result.error_code,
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
    "WriteStepResult",
    "StepRow",
    "ToolCallOutcome",
    "build_write_run_definition",
    "summarize_write_run",
    "effects_summary",
    "execute_read_tool",
    "start_write_tool",
    "write_status",
    "dispatch_tool_call",
]
