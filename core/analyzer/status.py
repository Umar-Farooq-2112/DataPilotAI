"""SPEC-018: the one query for "has this connection's analysis succeeded" - shared by the
auto-trigger (should it fire?) and the MCP creation gate (should it block?), so both read the
exact same notion of "analyzed" as `apps/api/routes/knowledge_map.py`'s existing
`knowledge_map_summary_route` already uses for `last_run_status`.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.tenancy import get_tenant_id
from core.engine.models import Run


async def latest_analysis_status(session: AsyncSession, connection_id: str) -> str | None:
    """The status of the most recent analysis run for this connection (`queued`, `running`,
    `waiting_approval`, `succeeded`, `failed`, `cancelled`), or `None` if one has never run."""
    run = (
        (
            await session.execute(
                select(Run)
                .where(
                    Run.tenant_id == get_tenant_id(),
                    Run.kind == "analysis",
                    Run.subject_type == "connection",
                    Run.subject_id == connection_id,
                )
                .order_by(Run.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    return run.status if run is not None else None


__all__ = ["latest_analysis_status"]
