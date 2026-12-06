"""Starting an analysis run (SPEC-008 R10, SPEC-018 R3): the one path shared by the manual
`POST /v1/connections/{id}/analyze` button and the auto-trigger after a connection's first
successful test, so both start the run and write the `connection.analyze` audit row identically.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from core.analyzer.status import latest_analysis_status
from core.analyzer.workflow import build_analysis_workflow
from core.common.audit import record_audit
from core.common.settings import get_settings
from core.engine import service as engine_service
from core.engine.models import Run

AUTO_ANALYZE_ACTOR = "system:auto_analyze"


async def start_analysis(
    session: AsyncSession,
    connection_id: str,
    *,
    actor: str,
    options: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> Run:
    """Starts an analysis run for `connection_id`; `options` (sample_policy, include_tables,
    exclude_tables) are merged into the run's trigger input."""
    run = await engine_service.start_run(
        session,
        kind="analysis",
        definition=build_analysis_workflow(),
        mode="live",
        trigger="manual",
        input={"connection_id": connection_id, **(options or {})},
        idempotency_key=idempotency_key,
        subject=("connection", connection_id),
    )
    await record_audit(
        session,
        actor=actor,
        action="connection.analyze",
        subject_type="connection",
        subject_id=connection_id,
        details={"run_id": run.id},
    )
    return run


async def maybe_auto_analyze(
    session: AsyncSession, connection_id: str, test_status: str
) -> Run | None:
    """SPEC-018 R3: after a connection test, start an analysis only if the test came back `ready`,
    the operator flag is on, and this connection has never had an analysis run (of any outcome)."""
    if test_status != "ready" or not get_settings().require_connection_analysis:
        return None
    if await latest_analysis_status(session, connection_id) is not None:
        return None
    return await start_analysis(
        session,
        connection_id,
        actor=AUTO_ANALYZE_ACTOR,
        # Two tests racing past the check above still start only one run.
        idempotency_key=f"auto_analyze:{connection_id}",
    )


__all__ = ["AUTO_ANALYZE_ACTOR", "start_analysis", "maybe_auto_analyze"]
