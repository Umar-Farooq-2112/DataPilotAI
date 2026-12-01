"""`on_run_finished` (R6/R10): builds the practice report and destroys the scratch copy once a
practice run reaches a terminal state (`succeeded`/`failed`/`cancelled`) — on every path that can
finish a run (normal completion, a failed step, and cancellation), so the copy is never leaked.

Idempotent: a `practice_reports` row is written at most once (checked first), and
`PracticeTarget.destroy`/`admin.drop_database` is itself `DROP DATABASE IF EXISTS` (R10), so
calling this twice for the same run (e.g. a worker crash and the reaper both reaching it) is safe.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.ids import new_id
from core.common.settings import Settings
from core.db_gateway import gateway as db_gateway
from core.engine.models import Run
from core.observability.logging import get_logger
from core.practice.models import PracticeReport
from core.practice.report import build_report
from core.workflows.models import Agent

logger = get_logger("datapilot.practice.hooks")

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


async def on_run_finished(session: AsyncSession, run: Run, *, settings: Settings) -> None:
    if run.mode != "practice" or run.status not in _TERMINAL_STATUSES:
        return

    existing = (
        (await session.execute(select(PracticeReport).where(PracticeReport.run_id == run.id)))
        .scalars()
        .first()
    )
    if existing is None:
        report = await build_report(session, run)
        session.add(
            PracticeReport(
                id=new_id("prep"), tenant_id=run.tenant_id, run_id=run.id, report=report
            )
        )
        if report.get("verdict") == "would_succeed" and run.agent_id is not None:
            agent = await session.get(Agent, run.agent_id)
            if agent is not None and agent.status == "draft":
                agent.status = "practice"  # R8: nudges the user toward publishing
        await session.commit()

    try:
        await db_gateway.destroy_practice_copy(settings, run.id)
    except Exception:  # noqa: BLE001 - cleanup must never fail the run itself; the reaper (R10)
        # catches anything left behind on a TTL sweep.
        logger.info(f"practice copy cleanup deferred to the reaper for run_id={run.id}")


__all__ = ["on_run_finished"]
