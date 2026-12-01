"""System status (SPEC-014 R7): workers and the scheduler leader write short-TTL Redis keys;
`GET /v1/system/status` reads them back alongside a few cheap Postgres counts. A missing/expired
key just means "nothing to report" (a crashed worker ages out within `WORKER_KEY_TTL_SECONDS`),
never an error.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.settings import Settings, get_settings
from core.engine.models import StepQueueEntry
from core.policy.models import Approval

WORKER_KEY_TTL_SECONDS = 30
WORKER_KEY_PREFIX = "worker:"
SCHEDULER_LEADER_KEY = "scheduler:leader"


async def write_worker_heartbeat(
    redis: Redis, worker_id: str, *, started_at: datetime, concurrency: int, current_steps: int
) -> None:
    payload = {
        "started_at": started_at.isoformat(),
        "concurrency": concurrency,
        "current_steps": current_steps,
    }
    await redis.set(
        f"{WORKER_KEY_PREFIX}{worker_id}", json.dumps(payload), ex=WORKER_KEY_TTL_SECONDS
    )


async def write_scheduler_leader(redis: Redis, worker_id: str) -> None:
    payload = {"worker_id": worker_id, "last_tick": datetime.now(UTC).isoformat()}
    await redis.set(SCHEDULER_LEADER_KEY, json.dumps(payload), ex=WORKER_KEY_TTL_SECONDS)


class WorkerStatus(BaseModel):
    worker_id: str
    started_at: datetime
    concurrency: int
    current_steps: int


class SchedulerStatus(BaseModel):
    worker_id: str
    last_tick: datetime


class SystemStatusOut(BaseModel):
    workers: list[WorkerStatus]
    queue_depth: int
    oldest_ready_age_seconds: float | None
    scheduler: SchedulerStatus | None
    practice_copies: int
    pending_approvals: int
    grafana_url: str | None


async def _scan_workers(redis: Redis) -> list[WorkerStatus]:
    workers: list[WorkerStatus] = []
    async for key in redis.scan_iter(match=f"{WORKER_KEY_PREFIX}*"):
        raw = await redis.get(key)
        if raw is None:
            continue
        data: dict[str, Any] = json.loads(raw)
        workers.append(
            WorkerStatus(
                worker_id=key[len(WORKER_KEY_PREFIX) :],
                started_at=datetime.fromisoformat(data["started_at"]),
                concurrency=data["concurrency"],
                current_steps=data["current_steps"],
            )
        )
    return workers


async def get_system_status(
    session: AsyncSession, redis: Redis, *, practice_copies: int, settings: Settings | None = None
) -> SystemStatusOut:
    """`practice_copies` is supplied by the caller (`apps.api.routes.system`), which -- like
    `apps.api.routes.connections` before it -- is one of the few API-layer call sites allowed to
    reach `core.db_gateway.gateway` directly (see `.importlinter`'s psycopg contract's
    `ignore_imports`): this module itself must stay off that path, since `core.observability` is
    one of the modules the same contract forbids from ever reaching `psycopg`, even indirectly."""
    settings = settings or get_settings()
    workers = await _scan_workers(redis)

    depth = (
        await session.execute(
            select(func.count(StepQueueEntry.id)).where(StepQueueEntry.lease_owner.is_(None))
        )
    ).scalar_one()
    oldest_ready_at = (
        await session.execute(
            select(func.min(StepQueueEntry.ready_at)).where(StepQueueEntry.lease_owner.is_(None))
        )
    ).scalar_one()
    oldest_age = (datetime.now(UTC) - oldest_ready_at).total_seconds() if oldest_ready_at else None

    raw_leader = await redis.get(SCHEDULER_LEADER_KEY)
    scheduler = None
    if raw_leader is not None:
        data = json.loads(raw_leader)
        scheduler = SchedulerStatus(
            worker_id=data["worker_id"], last_tick=datetime.fromisoformat(data["last_tick"])
        )

    pending_approvals = (
        await session.execute(select(func.count(Approval.id)).where(Approval.status == "pending"))
    ).scalar_one()

    return SystemStatusOut(
        workers=workers,
        queue_depth=depth,
        oldest_ready_age_seconds=oldest_age,
        scheduler=scheduler,
        practice_copies=practice_copies,
        pending_approvals=pending_approvals,
        grafana_url=settings.grafana_url,
    )


__all__ = [
    "WORKER_KEY_TTL_SECONDS",
    "write_worker_heartbeat",
    "write_scheduler_leader",
    "WorkerStatus",
    "SchedulerStatus",
    "SystemStatusOut",
    "get_system_status",
]
