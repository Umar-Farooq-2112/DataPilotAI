"""R10: a backstop for `core/practice/hooks.py`'s `on_run_finished` (which drops the scratch
database as soon as its run finishes) — sweeps every `PRACTICE_REAP_INTERVAL_SECONDS` (scheduler
leader, R10 says "every 10 minutes") for any scratch database with no live run, or older than
`PRACTICE_COPY_TTL_HOURS`, and drops it. Covers runs a crash left stuck (never reaching a terminal
status) and anything `on_run_finished` itself failed to clean up.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from core.common.settings import Settings
from core.db_gateway import gateway as db_gateway
from core.engine.models import Run

PRACTICE_REAP_INTERVAL_SECONDS = 600
SCRATCH_PREFIX = "dp_practice_"

_LIVE_STATUSES = frozenset({"queued", "running", "waiting_approval"})


def _run_id_from_db_name(name: str) -> str | None:
    if not name.startswith(SCRATCH_PREFIX):
        return None
    raw = name[len(SCRATCH_PREFIX):]
    return "run_" + raw.upper()


async def reap_orphan_copies(session: AsyncSession, *, settings: Settings) -> list[str]:
    databases = await db_gateway.list_practice_databases(settings)
    cutoff = datetime.now(UTC) - timedelta(hours=settings.practice_copy_ttl_hours)
    dropped: list[str] = []
    for name in databases:
        run_id = _run_id_from_db_name(name)
        run = await session.get(Run, run_id) if run_id is not None else None
        if run is not None and run.status in _LIVE_STATUSES and run.created_at >= cutoff:
            continue  # a genuinely in-flight practice run; leave its copy alone
        if run_id is not None:
            await db_gateway.destroy_practice_copy(settings, run_id)
        dropped.append(name)
    return dropped


__all__ = ["PRACTICE_REAP_INTERVAL_SECONDS", "reap_orphan_copies"]
