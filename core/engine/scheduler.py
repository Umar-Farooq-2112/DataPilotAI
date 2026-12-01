"""The cron scheduler (R11): one leader at a time via `pg_try_advisory_lock`, firing due triggers
into runs with an idempotency key derived from `(trigger_id, scheduled_for)` so a double fire or a
restart mid-tick can never create two runs for the same scheduled time (AC1).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.common.settings import Settings
from core.common.tenancy import tenant_context
from core.engine.models import StepQueueEntry
from core.engine.service import check_suspension_timeouts, start_run
from core.observability import metrics
from core.observability.budgets import evaluate_budgets
from core.observability.logging import get_logger
from core.observability.tracing import new_root_trace
from core.policy.approvals import expire_overdue
from core.policy.models import Approval
from core.practice.reaper import PRACTICE_REAP_INTERVAL_SECONDS, reap_orphan_copies
from core.triggers.models import Trigger
from core.triggers.service import compute_next_fire_at
from core.workflows.models import Agent, Workflow

BUDGET_EVAL_INTERVAL_SECONDS = 300  # R2: every 5 minutes

logger = get_logger("datapilot.engine.scheduler")

SCHEDULER_LOCK_KEY = 0x44505343484544  # "DPSCHED", arbitrary constant (R11)

_last_practice_reap: datetime | None = None
_last_budget_eval: datetime | None = None


async def try_acquire_leadership(session: AsyncSession) -> bool:
    result = await session.execute(
        text("SELECT pg_try_advisory_lock(:key)"), {"key": SCHEDULER_LOCK_KEY}
    )
    acquired = bool(result.scalar_one())
    await session.commit()
    return acquired


async def release_leadership(session: AsyncSession) -> None:
    await session.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEDULER_LOCK_KEY})
    await session.commit()


def schedule_idempotency_key(trigger_id: str, scheduled_for: datetime) -> str:
    raw = f"{trigger_id}:{scheduled_for.isoformat()}".encode()
    return "sched_" + hashlib.sha256(raw).hexdigest()


async def tick(session_factory: async_sessionmaker[AsyncSession], *, settings: Settings) -> int:
    """Called by the elected leader every `SCHEDULER_TICK_SECONDS` (5s, R11). Returns the number
    of runs fired."""
    async with session_factory() as session:
        due = (
            (
                await session.execute(
                    select(Trigger)
                    .where(Trigger.enabled.is_(True), Trigger.next_fire_at <= datetime.now(UTC))
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )

        fired = 0
        for trigger in due:
            with tenant_context(trigger.tenant_id):
                fired += await _fire_if_within_grace(session, trigger, settings=settings)
        await session.commit()

        timed_out = await check_suspension_timeouts(session)
        if timed_out:
            logger.info(f"suspension_timeouts_signalled count={timed_out}")

        expired = await expire_overdue(session)
        if expired:
            logger.info(f"approvals_expired count={len(expired)}")
        await session.commit()

        await _maybe_reap_practice_copies(session, settings=settings)
        await _record_queue_and_approval_gauges(session)
        await _maybe_evaluate_budgets(session_factory)

        return fired


async def _record_queue_and_approval_gauges(session: AsyncSession) -> None:
    """R4/R7: `dp_queue_depth`, `dp_queue_oldest_ready_age_seconds`, `dp_approvals_pending` are
    plain counts, cheap enough to refresh every 5s tick rather than throttle like the practice
    reaper below."""
    depth = (
        await session.execute(
            select(func.count(StepQueueEntry.id)).where(StepQueueEntry.lease_owner.is_(None))
        )
    ).scalar_one()
    metrics.queue_depth.set(depth)

    oldest_ready_at = (
        await session.execute(
            select(func.min(StepQueueEntry.ready_at)).where(StepQueueEntry.lease_owner.is_(None))
        )
    ).scalar_one()
    age = (datetime.now(UTC) - oldest_ready_at).total_seconds() if oldest_ready_at else 0.0
    metrics.queue_oldest_ready_age_seconds.set(age)

    pending_approvals = (
        await session.execute(select(func.count(Approval.id)).where(Approval.status == "pending"))
    ).scalar_one()
    metrics.approvals_pending.set(pending_approvals)


async def _maybe_evaluate_budgets(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """R2: every `BUDGET_EVAL_INTERVAL_SECONDS` (5 minutes), not every 5s tick."""
    global _last_budget_eval
    now = datetime.now(UTC)
    if (
        _last_budget_eval is not None
        and (now - _last_budget_eval).total_seconds() < BUDGET_EVAL_INTERVAL_SECONDS
    ):
        return
    _last_budget_eval = now
    created = await evaluate_budgets(session_factory)
    if created:
        logger.info(f"budgets_evaluated notifications_created={created}")


async def _maybe_reap_practice_copies(session: AsyncSession, *, settings: Settings) -> None:
    """R10: every `PRACTICE_REAP_INTERVAL_SECONDS` (10 minutes), not every 5s tick."""
    global _last_practice_reap
    now = datetime.now(UTC)
    if (
        _last_practice_reap is not None
        and (now - _last_practice_reap).total_seconds() < PRACTICE_REAP_INTERVAL_SECONDS
    ):
        return
    _last_practice_reap = now
    dropped = await reap_orphan_copies(session, settings=settings)
    if dropped:
        logger.info(f"practice_copies_reaped count={len(dropped)}")


async def _fire_if_within_grace(
    session: AsyncSession, trigger: Trigger, *, settings: Settings
) -> int:
    assert trigger.next_fire_at is not None
    scheduled_for = trigger.next_fire_at
    age_seconds = (datetime.now(UTC) - scheduled_for).total_seconds()
    next_fire_at = compute_next_fire_at(trigger.type, trigger.config, after=datetime.now(UTC))

    if age_seconds > settings.scheduler_grace_seconds:
        logger.info(
            f"schedule_skipped trigger_id={trigger.id} scheduled_for={scheduled_for.isoformat()} "
            f"age_seconds={age_seconds}"
        )
        trigger.next_fire_at = next_fire_at
        return 0

    agent = await session.get(Agent, trigger.agent_id)
    if agent is None or agent.current_workflow_id is None or agent.status != "live":
        trigger.next_fire_at = next_fire_at
        return 0
    workflow = await session.get(Workflow, agent.current_workflow_id)
    if workflow is None:
        trigger.next_fire_at = next_fire_at
        return 0

    idem_key = schedule_idempotency_key(trigger.id, scheduled_for)
    with new_root_trace(
        "scheduler.fire", trigger_id=trigger.id, agent_id=agent.id
    ) as trace_context:
        await start_run(
            session,
            kind="agent",
            agent_id=agent.id,
            workflow_id=workflow.id,
            definition=workflow.definition,
            mode="live",
            trigger="schedule",
            input={},
            idempotency_key=idem_key,
            scheduled_for=scheduled_for,
            trace_context=trace_context,
        )
    trigger.next_fire_at = next_fire_at
    return 1


async def catch_up_on_startup(
    session_factory: async_sessionmaker[AsyncSession], *, settings: Settings
) -> int:
    """After downtime (R11): fire once per trigger if the missed time is within the grace window,
    otherwise skip and log. Implemented by `tick` itself (`age_seconds` covers both a live tick
    running late and a restart), so startup just calls `tick` once."""
    return await tick(session_factory, settings=settings)


__all__ = [
    "try_acquire_leadership",
    "release_leadership",
    "tick",
    "catch_up_on_startup",
    "schedule_idempotency_key",
]
