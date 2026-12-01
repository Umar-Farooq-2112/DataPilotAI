"""Recording `mcp_calls` rows and the abuse circuit breaker (SPEC-013 R8/R9)."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.channels.models import ChannelEndpoint, McpCall
from core.common.audit import record_audit
from core.common.ids import new_id
from core.common.tenancy import get_tenant_id

logger = logging.getLogger(__name__)

CallStatus = Literal["ok", "error", "blocked", "rate_limited", "pending_approval"]
CallSource = Literal["mcp", "ui"]

BLOCKED_CALLS_THRESHOLD = 20
BLOCKED_CALLS_WINDOW_MINUTES = 5


def args_hash(arguments: dict[str, Any]) -> str:
    """R9: arguments are never stored, only a hash (and the argument *names*, via the caller)."""
    raw = json.dumps(arguments, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def record_call(
    session: AsyncSession,
    *,
    endpoint_id: str,
    tool: str,
    source: CallSource,
    status: CallStatus,
    duration_ms: int,
    row_count: int | None,
    error_code: str | None,
    arguments: dict[str, Any],
) -> McpCall:
    row = McpCall(
        id=new_id("mcp"),
        tenant_id=get_tenant_id(),
        endpoint_id=endpoint_id,
        tool=tool,
        source=source,
        status=status,
        duration_ms=duration_ms,
        row_count=row_count,
        error_code=error_code,
        args_hash=args_hash(arguments),
    )
    session.add(row)
    await session.flush()
    if status == "blocked":
        await _maybe_trip_circuit(session, endpoint_id=endpoint_id)
    return row


async def record_write_audit(
    session: AsyncSession, *, endpoint_id: str, tool: str, run_id: str, outcome: str
) -> None:
    await record_audit(
        session,
        actor="system:mcp",
        action="mcp_endpoint.write_call",
        subject_type="channel_endpoint",
        subject_id=endpoint_id,
        details={"tool": tool, "run_id": run_id, "outcome": outcome},
    )


async def _maybe_trip_circuit(session: AsyncSession, *, endpoint_id: str) -> None:
    """R8: 20 `blocked` calls in 5 minutes from one endpoint logs a security event and, when
    `MCP_AUTO_DISABLE_ON_ABUSE` is set, disables the endpoint."""
    from core.common.settings import get_settings

    since = datetime.now(UTC) - timedelta(minutes=BLOCKED_CALLS_WINDOW_MINUTES)
    count = (
        await session.execute(
            select(func.count(McpCall.id)).where(
                McpCall.endpoint_id == endpoint_id,
                McpCall.status == "blocked",
                McpCall.created_at >= since,
            )
        )
    ).scalar_one()
    if count < BLOCKED_CALLS_THRESHOLD:
        return
    logger.warning(
        "mcp.abuse_detected",
        extra={"endpoint_id": endpoint_id, "blocked_calls": count},
    )
    settings = get_settings()
    if not settings.mcp_auto_disable_on_abuse:
        return
    endpoint = await session.get(ChannelEndpoint, endpoint_id)
    if endpoint is not None and endpoint.enabled:
        endpoint.enabled = False
        await record_audit(
            session,
            actor="system:mcp",
            action="mcp_endpoint.auto_disable",
            subject_type="channel_endpoint",
            subject_id=endpoint_id,
            details={"reason": "abuse_circuit_breaker", "blocked_calls": count},
        )


__all__ = [
    "CallStatus",
    "CallSource",
    "args_hash",
    "record_call",
    "record_write_audit",
]
