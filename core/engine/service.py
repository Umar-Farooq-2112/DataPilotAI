"""The engine's public entry points (R2/R9/R10): `start_run`, `signal`, `cancel_run`. Async,
callable from any process (the API, the worker, the scheduler), each opening its own session.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.ids import new_id
from core.common.tenancy import get_tenant_id
from core.engine.graph import build_graph
from core.engine.models import Run, Step, StepQueueEntry
from core.observability.tracing import capture_trace_context

RunKind = Literal["agent", "analysis", "build", "suggest", "tool"]


class RunNotFound(LookupError):
    pass


class StepNotFound(LookupError):
    pass


async def start_run(
    session: AsyncSession,
    *,
    kind: RunKind,
    agent_id: str | None = None,
    workflow_id: str | None = None,
    definition: dict[str, Any],
    mode: str,
    trigger: str,
    input: dict[str, Any] | None,
    idempotency_key: str | None = None,
    subject: tuple[str, str] | None = None,
    scheduled_for: datetime | None = None,
    trace_context: dict[str, str] | None = None,
) -> Run:
    """R2: inserts the run and its first step in one transaction. A repeated `idempotency_key`
    returns the existing run rather than erroring or duplicating it.

    SPEC-014 R3: `trace_context` is the W3C `traceparent` carrier every step attempt's span will
    re-extract as its parent (continuing one trace across worker restarts, AC8). When the caller
    doesn't pass one explicitly (an HTTP request with an active `http.request` span), it's captured
    from whatever span is current right now; a scheduler-fired run passes its own fresh root
    instead (`core.engine.scheduler._fire_if_within_grace`)."""
    if trace_context is None:
        trace_context = capture_trace_context()
    if idempotency_key is not None:
        existing = (
            (await session.execute(select(Run).where(Run.idempotency_key == idempotency_key)))
            .scalars()
            .first()
        )
        if existing is not None:
            return existing

    graph = build_graph(definition)
    tenant_id = get_tenant_id()
    run = Run(
        id=new_id("run"),
        tenant_id=tenant_id,
        kind=kind,
        agent_id=agent_id,
        workflow_id=workflow_id,
        mode=mode,
        trigger_type=trigger,
        status="queued",
        idempotency_key=idempotency_key,
        definition=definition,
        input=input,
        scheduled_for=scheduled_for,
        subject_type=subject[0] if subject else None,
        subject_id=subject[1] if subject else None,
        trace_context=trace_context,
    )
    session.add(run)
    try:
        await session.flush()
    except IntegrityError:
        # A concurrent caller inserted the same idempotency_key first (R2/AC1): this run was
        # never created; return theirs.
        await session.rollback()
        if idempotency_key is not None:
            existing = (
                (await session.execute(select(Run).where(Run.idempotency_key == idempotency_key)))
                .scalars()
                .first()
            )
            if existing is not None:
                return existing
        raise

    start_node_id = graph.start_node_id
    step = Step(
        id=new_id("stp"),
        tenant_id=tenant_id,
        run_id=run.id,
        node_id=start_node_id,
        node_type=graph.node(start_node_id).type,
        attempt=1,
        status="pending",
        input={"trigger": input or {}},
    )
    session.add(step)
    await session.flush()
    session.add(
        StepQueueEntry(
            id=new_id("q"), tenant_id=tenant_id, step_id=step.id, ready_at=datetime.now(UTC)
        )
    )
    await session.commit()
    return run


async def signal(session: AsyncSession, step_id: str, payload: dict[str, Any]) -> None:
    """R9: stores `payload`, re-enqueues the step; `ctx.signal` is set on the next execution."""
    step = await session.get(Step, step_id)
    if step is None:
        raise StepNotFound(step_id)
    step.signal_payload = payload
    step.status = "pending"
    step.suspend_kind = None
    step.suspend_ref = None
    step.suspend_expires_at = None
    session.add(
        StepQueueEntry(
            id=new_id("q"),
            tenant_id=step.tenant_id,
            step_id=step.id,
            ready_at=datetime.now(UTC),
        )
    )
    run = await session.get(Run, step.run_id)
    if run is not None and run.status == "waiting_approval":
        run.status = "running"
    await session.commit()


async def check_suspension_timeouts(session: AsyncSession) -> int:
    """R9: "a timeout makes the engine signal `{timeout: true}` at `expires_at` (checked by the
    scheduler leader every 30 seconds)". Called from the scheduler's `tick()` (every 5s, a
    strictly more frequent superset of the required 30s cadence). Returns the number signalled."""
    expired = (
        (
            await session.execute(
                select(Step).where(
                    Step.status == "waiting_approval",
                    Step.suspend_expires_at.is_not(None),
                    Step.suspend_expires_at <= datetime.now(UTC),
                )
            )
        )
        .scalars()
        .all()
    )
    for step in expired:
        await signal(session, step.id, {"timeout": True})
    return len(expired)


async def cancel_run(session: AsyncSession, run_id: str, reason: str) -> Run:
    """R10: marks `cancel_requested`, drops pending queue rows, skips waiting steps; the run
    becomes `cancelled` once no step is still running (checked here and by the step that
    finishes next, see `core/engine/materialize.py`)."""
    run = await session.get(Run, run_id)
    if run is None:
        raise RunNotFound(run_id)
    run.cancel_requested = True

    steps = (await session.execute(select(Step).where(Step.run_id == run_id))).scalars().all()
    pending_or_waiting = [s for s in steps if s.status in ("pending", "waiting_approval")]
    running = [s for s in steps if s.status == "running"]

    for step in pending_or_waiting:
        step.status = "skipped"
    await session.execute(
        sa_delete(StepQueueEntry).where(
            StepQueueEntry.step_id.in_([s.id for s in pending_or_waiting])
        )
    )

    if not running:
        run.status = "cancelled"
        run.ended_at = datetime.now(UTC)
        run.error_code = "cancelled"
        run.error = reason
        from core.common.settings import get_settings
        from core.practice.hooks import on_run_finished

        await on_run_finished(session, run, settings=get_settings())
    await session.commit()
    return run


__all__ = ["start_run", "signal", "cancel_run", "RunNotFound", "StepNotFound", "RunKind"]
