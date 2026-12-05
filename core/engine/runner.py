"""The worker loop (R5): claim, run, heartbeat, reap. Polling-only (the `LISTEN`/`NOTIFY` wake-up
in `docs/engine/execution.md` is explicitly "best effort"; this implementation relies on polling
alone, which the spec requires to be correct on its own).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete as sa_delete
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.blocks.base import StepResult
from core.common.ids import new_id
from core.common.secrets import SecretsStore
from core.common.settings import Settings
from core.common.tenancy import tenant_context
from core.connectors.models import Connection
from core.db_gateway import gateway as db_gateway
from core.db_gateway.gateway import get_connection
from core.engine import materialize
from core.engine.context import (
    EngineStepContext,
    RunInfo,
    build_ancestor_context,
    build_side_effect_runner,
)
from core.engine.dbcontext import EngineDbContext
from core.engine.errors import (
    NonRetryableError,
    PolicyBlocked,
    RetryableError,
    StepSuspended,
    ValidationFailed,
    error_payload,
)
from core.engine.graph import GraphError, build_graph
from core.engine.llmcontext import EngineLlmContext
from core.engine.models import Run, Step, StepAttempt, StepQueueEntry
from core.llm_gateway.testing import use_fake_gateway
from core.observability import metrics
from core.observability.logging import get_logger, log_context
from core.observability.tracing import run_span, step_span
from core.practice.config import practice_llm_mode
from core.workflows.models import Agent

logger = get_logger("datapilot.engine.runner")

_BACKOFF_SECONDS = (2, 4, 8)
_BACKOFF_CAP = 60

_NODE_ERRORS = (RetryableError, NonRetryableError, ValidationFailed, PolicyBlocked)


def backoff_seconds(attempt: int) -> int:
    """`attempt` is the attempt number that just failed (1-indexed)."""
    if attempt <= len(_BACKOFF_SECONDS):
        return _BACKOFF_SECONDS[attempt - 1]
    return _BACKOFF_CAP


async def claim_step(session: AsyncSession, *, worker_id: str, lease_seconds: int) -> str | None:
    """The claim SQL from `docs/engine/execution.md`. The worker claims across every tenant's
    steps; tenancy is entered once a step is claimed (R5)."""
    result = await session.execute(
        text(
            """
            WITH next AS (
                SELECT step_id FROM step_queue
                WHERE lease_owner IS NULL AND ready_at <= now()
                ORDER BY priority DESC, ready_at
                FOR UPDATE SKIP LOCKED LIMIT 1
            )
            UPDATE step_queue q
            SET lease_owner = :worker_id,
                lease_expires_at = now() + make_interval(secs => :lease_seconds)
            FROM next WHERE q.step_id = next.step_id
            RETURNING q.step_id
            """
        ),
        {"worker_id": worker_id, "lease_seconds": lease_seconds},
    )
    row = result.first()
    await session.commit()
    return row[0] if row is not None else None


async def heartbeat_lease(
    session: AsyncSession, *, step_id: str, worker_id: str, lease_seconds: int
) -> None:
    await session.execute(
        text(
            """
            UPDATE step_queue
            SET lease_expires_at = now() + make_interval(secs => :lease_seconds)
            WHERE step_id = :step_id AND lease_owner = :worker_id
            """
        ),
        {"step_id": step_id, "worker_id": worker_id, "lease_seconds": lease_seconds},
    )
    await session.commit()


async def reap_expired_leases(session: AsyncSession, *, settings: Settings) -> list[str]:
    """R5: releases expired leases, recording a `lease_expired` attempt; a step that expires
    `max_attempts` times fails with `worker_crashed` (poison-pill protection)."""
    result = await session.execute(
        select(StepQueueEntry).where(
            StepQueueEntry.lease_owner.is_not(None),
            StepQueueEntry.lease_expires_at < datetime.now(UTC),
        )
    )
    expired = list(result.scalars().all())
    reaped: list[str] = []
    for entry in expired:
        step = await session.get(Step, entry.step_id)
        if step is None:
            continue
        with tenant_context(step.tenant_id):
            attempt_row = (
                (
                    await session.execute(
                        select(StepAttempt).where(
                            StepAttempt.step_id == step.id, StepAttempt.attempt == step.attempt
                        )
                    )
                )
                .scalars()
                .first()
            )
            if attempt_row is not None and attempt_row.outcome is None:
                attempt_row.outcome = "lease_expired"
                attempt_row.ended_at = datetime.now(UTC)
                attempt_row.error = {"code": "lease_expired", "message": "worker lease expired"}
                metrics.lease_expired_total.add(1)
            elif attempt_row is None:
                # A worker that crashed between claiming the lease and its first write to
                # `execute_claimed_step` (the exact scenario this poison-pill protection exists
                # for) never got the chance to insert its own attempt row; record one now so
                # every claimed lease leaves an audit trail, matching this function's own promise.
                session.add(
                    StepAttempt(
                        id=new_id("att"),
                        tenant_id=step.tenant_id,
                        step_id=step.id,
                        attempt=step.attempt,
                        worker_id=entry.lease_owner,
                        started_at=entry.lease_expires_at,
                        ended_at=datetime.now(UTC),
                        outcome="lease_expired",
                        error={"code": "lease_expired", "message": "worker lease expired"},
                    )
                )
                metrics.lease_expired_total.add(1)

            if step.attempt >= step.max_attempts:
                run = await session.get(Run, step.run_id)
                if run is not None and run.status not in ("succeeded", "failed", "cancelled"):
                    await materialize.materialize_failure(
                        session,
                        run=run,
                        step=step,
                        exc=NonRetryableError("worker crashed 3 times", code="worker_crashed"),
                    )
                step.status = "failed"
                step.error = "worker_crashed"
            else:
                step.attempt += 1
                step.status = "pending"
                entry.lease_owner = None
                entry.lease_expires_at = None
                entry.ready_at = datetime.now(UTC)
            reaped.append(step.id)
    if expired:
        await session.commit()
    return reaped


async def execute_claimed_step(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    step_id: str,
    worker_id: str,
    settings: Settings,
    llm_gateway: Any,
    secrets_store: SecretsStore,
) -> None:
    """Runs the node for one claimed step and commits its outcome (R3/R5/R6)."""
    async with session_factory() as session:
        step = await session.get(Step, step_id)
        if step is None or step.status not in ("pending", "running"):
            return  # cancelled or already handled by another worker; nothing to do
        with (
            tenant_context(step.tenant_id),
            log_context(tenant_id=step.tenant_id, run_id=step.run_id, step_id=step.id),
        ):
            run = await session.get(Run, step.run_id)
            if run is None:
                return
            was_unstarted = run.status in ("queued", "waiting_approval")
            if was_unstarted:
                run.status = "running"
            if run.started_at is None:
                run.started_at = datetime.now(UTC)
                metrics.runs_total.add(1, {"kind": run.kind, "mode": run.mode, "status": "started"})

            queue_entry = (
                (
                    await session.execute(
                        select(StepQueueEntry).where(StepQueueEntry.step_id == step.id)
                    )
                )
                .scalars()
                .first()
            )
            step.status = "running"
            if step.started_at is None:
                step.started_at = datetime.now(UTC)
                if queue_entry is not None:
                    # SPEC-007's target metric (R4): time a ready step spent waiting for a worker
                    # to claim and start it -- queueing + claim latency, not node execution time.
                    overhead = (step.started_at - queue_entry.ready_at).total_seconds()
                    metrics.engine_overhead_seconds.record(max(overhead, 0.0))

            # A step resuming after suspend/signal re-enters this same attempt number (`signal()`
            # never increments `step.attempt`), so its attempt row already exists, finalized with
            # outcome="suspended" by `_suspend_attempt` -- continue that row rather than inserting
            # a second one for the same `(step_id, attempt)` (unique).
            existing_attempt = (
                (
                    await session.execute(
                        select(StepAttempt).where(
                            StepAttempt.step_id == step.id, StepAttempt.attempt == step.attempt
                        )
                    )
                )
                .scalars()
                .first()
            )
            if existing_attempt is not None:
                attempt_id = existing_attempt.id
                existing_attempt.worker_id = worker_id
                existing_attempt.outcome = None
                existing_attempt.ended_at = None
                existing_attempt.error = None
            else:
                attempt_id = new_id("att")
                session.add(
                    StepAttempt(
                        id=attempt_id,
                        tenant_id=step.tenant_id,
                        step_id=step.id,
                        attempt=step.attempt,
                        worker_id=worker_id,
                        started_at=datetime.now(UTC),
                    )
                )
            await session.commit()

            try:
                graph = build_graph(run.definition)
                node_spec = graph.node_spec(step.node_id)
                node_entry = graph.node(step.node_id)
            except GraphError as exc:
                await _fail_attempt(
                    session_factory,
                    step_id=step.id,
                    run_id=run.id,
                    attempt_id=attempt_id,
                    exc=NonRetryableError(str(exc), code="unknown_node_type"),
                    retryable=False,
                )
                return

            trigger_payload = run.input or {}
            ancestor_context = await build_ancestor_context(
                session, step, trigger_payload=trigger_payload
            )
            connection = await _load_connection(session, run)

        try:
            block = _block_instance(node_entry.type)
        except KeyError:
            # Fail closed (CLAUDE.md): an unregistered node type must fail this step with a clear
            # error, not raise past every try/except here, which previously crashed this whole
            # function with an uncaught `KeyError` -- the caller (`apps/worker/main.py`'s
            # `step_runner_loop`) only logs and moves on, so the step stayed "running" forever and
            # got silently re-claimed and re-crashed every lease interval instead of ever failing.
            await _fail_attempt(
                session_factory,
                step_id=step.id,
                run_id=run.id,
                attempt_id=attempt_id,
                exc=NonRetryableError(
                    f"node type {node_entry.type!r} is not registered with the worker",
                    code="unknown_node_type",
                ),
                retryable=False,
            )
            return
        config = node_spec.config_model.model_validate(node_entry.config)

        side_effect_runner = build_side_effect_runner(
            session_factory, run_id=run.id, step_id=step.id, item_index=step.item_index
        )
        practice_connector = (
            _practice_connector(run, settings)
            if run.mode == "practice" and step.node_type != "_practice_prepare"
            else None
        )
        db_ctx = EngineDbContext(
            session=session,
            secrets=secrets_store,
            settings=settings,
            connection=connection,
            session_factory=session_factory,
            run_id=run.id,
            step_id=step.id,
            agent_id=run.agent_id,
            practice_connector=practice_connector,
        )
        effective_llm_gateway = llm_gateway
        if run.mode == "practice" and practice_llm_mode(run) == "fake":
            # R6: `llm: "fake"` routes every tier to the `fake` provider with schema-valid
            # placeholder outputs and zero recorded cost.
            effective_llm_gateway = use_fake_gateway().gateway
        llm_ctx = EngineLlmContext(
            gateway=effective_llm_gateway, tenant_id=step.tenant_id, run_id=run.id, step_id=step.id
        )
        run_info = RunInfo(
            run_id=run.id,
            agent_id=run.agent_id,
            workflow_id=run.workflow_id,
            mode=run.mode,
            kind=run.kind,
            trigger_type=run.trigger_type,
            trigger_payload=trigger_payload,
        )
        ctx = EngineStepContext(
            db=db_ctx,
            llm=llm_ctx,
            run=run_info,
            side_effect_runner=side_effect_runner,
            logger=logger,
            signal_payload=step.signal_payload,
        )

        step_timer_start = time.monotonic()

        def _record_step_metric(status: str) -> None:
            metrics.steps_total.add(1, {"node_type": step.node_type, "status": status})
            metrics.step_duration_seconds.record(
                time.monotonic() - step_timer_start, {"node_type": step.node_type}
            )

        try:
            with (
                tenant_context(step.tenant_id),
                log_context(tenant_id=step.tenant_id, run_id=step.run_id, step_id=step.id),
                run_span(run.id, kind=run.kind, mode=run.mode, trace_context=run.trace_context),
                step_span(step.id, node_type=step.node_type, attempt=step.attempt),
            ):
                result: StepResult = await block.run(ctx, config, ancestor_context)
        except StepSuspended as exc:
            # `ctx.db` may have committed an inline schema snapshot (R14) during the attempt;
            # persist that regardless of how the attempt ended.
            await session.commit()
            _record_step_metric("suspended")
            await _suspend_attempt(session_factory, step_id=step.id, attempt_id=attempt_id, exc=exc)
            return
        except _NODE_ERRORS as exc:
            await session.commit()
            _record_step_metric("retry" if isinstance(exc, RetryableError) else "failed")
            await _fail_attempt(
                session_factory,
                step_id=step.id,
                run_id=run.id,
                attempt_id=attempt_id,
                exc=exc,
                retryable=isinstance(exc, RetryableError),
            )
            return
        except Exception as exc:  # noqa: BLE001 - a node bug fails the step, never the worker
            await session.commit()
            _record_step_metric("failed")
            await _fail_attempt(
                session_factory,
                step_id=step.id,
                run_id=run.id,
                attempt_id=attempt_id,
                exc=NonRetryableError(str(exc), code="internal_error"),
                retryable=False,
            )
            return

        await session.commit()
        _record_step_metric("succeeded")
        await _succeed_attempt(
            session_factory,
            step_id=step.id,
            run_id=run.id,
            attempt_id=attempt_id,
            result=result,
            ancestor_context=ancestor_context,
            settings=settings,
        )


def _block_instance(node_type: str) -> Any:
    from core.analyzer import nodes as kb_nodes
    from core.blocks import (
        ai_step,
        approval,
        condition,
        db_read,
        db_write,
        decide,
        for_each,
        mcp_write,
        notify,
        practice_prepare,
        transform,
    )

    mapping: dict[str, Any] = {
        "ai_step": ai_step.AiStepBlock,
        "approval": approval.ApprovalBlock,
        "condition": condition.ConditionBlock,
        "db_read": db_read.DbReadBlock,
        "db_write": db_write.DbWriteBlock,
        "decide": decide.DecideBlock,
        "for_each": for_each.ForEachBlock,
        "mcp_write": mcp_write.McpWriteBlock,
        "notify": notify.NotifyBlock,
        "_practice_prepare": practice_prepare.PracticePrepareBlock,
        "transform": transform.TransformBlock,
        # SPEC-008's analysis workflow (`core/analyzer/workflow.py`) is built in code, not
        # user-authored, but it still runs through this same dispatch -- these were missing
        # entirely, so every `kb_snapshot` step (the first node of every analysis run) raised an
        # uncaught `KeyError` outside this function's caller's try/except, leaving the run stuck
        # "running" forever instead of failing with a visible error (see runner.py's
        # `execute_claimed_step`, which only wraps `block.run(...)`, not `_block_instance(...)`).
        "kb_snapshot": kb_nodes.KbSnapshotBlock,
        "kb_profile_table": kb_nodes.KbProfileTableBlock,
        "kb_meanings": kb_nodes.KbMeaningsBlock,
        "kb_relationships": kb_nodes.KbRelationshipsBlock,
        "kb_rules": kb_nodes.KbRulesBlock,
        "kb_trends": kb_nodes.KbTrendsBlock,
        "kb_persist": kb_nodes.KbPersistBlock,
    }
    if node_type in mapping:
        return mapping[node_type]()
    from core.blocks.testing import TEST_BLOCKS

    return TEST_BLOCKS[node_type]()


async def _load_connection(session: AsyncSession, run: Run) -> Connection | None:
    # SPEC-008 R1: an analysis run has no agent, but is itself bound to a connection
    # (subject_type="connection", subject_id=<connection id>) - kb_* nodes need ctx.db exactly
    # like an agent-run's db_read/db_write nodes do, just resolved from the run's subject instead
    # of an agent's connection_id.
    connection_id = None
    if run.subject_type == "connection" and run.subject_id is not None:
        connection_id = run.subject_id
    elif run.subject_type == "mcp_endpoint" and run.subject_id is not None:
        # SPEC-013 R7: an MCP-write run is bound to an endpoint, not a connection directly;
        # resolve through `channel_endpoints` exactly like an analysis run resolves through
        # `subject_type == "connection"` above.
        from core.channels.models import ChannelEndpoint

        endpoint = await session.get(ChannelEndpoint, run.subject_id)
        connection_id = endpoint.connection_id if endpoint is not None else None
    elif run.agent_id is not None:
        agent = await session.get(Agent, run.agent_id)
        connection_id = agent.connection_id if agent is not None else None
    if connection_id is None:
        return None
    try:
        return await get_connection(session, connection_id)
    except Exception:  # noqa: BLE001 - no connection available is not fatal to every node type
        return None


def _practice_connector(run: Run, settings: Settings) -> Any:
    """SPEC-012 R6: every step of a practice run except `_practice_prepare` itself talks to the
    scratch database, named deterministically from the run id alone (R10) so this needs no extra
    state beyond `run.id` and `PRACTICE_ADMIN_URL`. Built through `core.db_gateway.gateway`
    (not `core.connectors.postgres.*` directly): this module must never import anything that
    transitively reaches `psycopg` outside that one sanctioned bridge."""
    return db_gateway.practice_scratch_connector(settings, run.id)


async def _suspend_attempt(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    step_id: str,
    attempt_id: str,
    exc: StepSuspended,
) -> None:
    async with session_factory() as session:
        step = await session.get(Step, step_id)
        assert step is not None
        with tenant_context(step.tenant_id):
            step.status = "waiting_approval"
            step.suspend_kind = exc.kind
            step.suspend_ref = exc.ref
            step.suspend_expires_at = datetime.now(UTC) + timedelta(seconds=exc.timeout_seconds)
            step.signal_payload = None
            attempt = await session.get(StepAttempt, attempt_id)
            if attempt is not None:
                attempt.outcome = "suspended"
                attempt.ended_at = datetime.now(UTC)
            await session.execute(
                sa_delete(StepQueueEntry).where(StepQueueEntry.step_id == step_id)
            )
            run = await session.get(Run, step.run_id)
            if run is not None and run.status == "running":
                run.status = "waiting_approval"
            await session.commit()
            with log_context(tenant_id=step.tenant_id, run_id=step.run_id, step_id=step.id):
                logger.info(
                    f"step_attempt node_type={step.node_type} attempt={step.attempt} "
                    f"outcome=suspended kind={exc.kind}"
                )


async def _fail_attempt(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    step_id: str,
    run_id: str,
    attempt_id: str,
    exc: BaseException,
    retryable: bool,
) -> None:
    async with session_factory() as session:
        step = await session.get(Step, step_id)
        run = await session.get(Run, run_id)
        if step is None or run is None:
            return
        with tenant_context(step.tenant_id):
            attempt = await session.get(StepAttempt, attempt_id)
            payload = error_payload(exc)
            can_retry = retryable and step.attempt < step.max_attempts

            if can_retry:
                metrics.retries_total.add(1, {"error_class": payload["code"]})
                if attempt is not None:
                    attempt.outcome = "retry"
                    attempt.ended_at = datetime.now(UTC)
                    attempt.error = payload
                delay = backoff_seconds(step.attempt)
                step.attempt += 1
                step.status = "pending"
                step.error = payload["message"]
                queue_row = (
                    (
                        await session.execute(
                            select(StepQueueEntry).where(StepQueueEntry.step_id == step_id)
                        )
                    )
                    .scalars()
                    .first()
                )
                if queue_row is not None:
                    queue_row.lease_owner = None
                    queue_row.lease_expires_at = None
                    queue_row.ready_at = datetime.now(UTC) + timedelta(seconds=delay)
            else:
                if attempt is not None:
                    attempt.outcome = "failed"
                    attempt.ended_at = datetime.now(UTC)
                    attempt.error = payload
                step.status = "failed"
                step.ended_at = datetime.now(UTC)
                step.error = payload["message"]
                await materialize.materialize_failure(session, run=run, step=step, exc=exc)
            await session.commit()
            with log_context(tenant_id=step.tenant_id, run_id=step.run_id, step_id=step.id):
                outcome = "retry" if can_retry else "failed"
                logger.info(
                    f"step_attempt node_type={step.node_type} attempt={step.attempt} "
                    f"outcome={outcome} code={payload['code']}"
                )


async def _succeed_attempt(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    step_id: str,
    run_id: str,
    attempt_id: str,
    result: StepResult,
    ancestor_context: dict[str, Any],
    settings: Settings,
) -> None:
    async with session_factory() as session:
        step = await session.get(Step, step_id)
        run = await session.get(Run, run_id)
        if step is None or run is None:
            return
        with tenant_context(step.tenant_id):
            graph = build_graph(run.definition)
            step.status = "succeeded"
            step.ended_at = datetime.now(UTC)
            attempt = await session.get(StepAttempt, attempt_id)
            if attempt is not None:
                attempt.outcome = "succeeded"
                attempt.ended_at = datetime.now(UTC)
            await materialize.materialize_success(
                session,
                run=run,
                graph=graph,
                step=step,
                output=result.output,
                branch=result.branch,
                ancestor_context=ancestor_context,
                max_inline_bytes=settings.step_inline_max_bytes,
                max_attempts=settings.step_max_attempts,
            )
            await session.commit()
            with log_context(tenant_id=step.tenant_id, run_id=step.run_id, step_id=step.id):
                logger.info(
                    f"step_attempt node_type={step.node_type} attempt={step.attempt} "
                    f"outcome=succeeded"
                )


__all__ = [
    "claim_step",
    "heartbeat_lease",
    "reap_expired_leases",
    "execute_claimed_step",
    "backoff_seconds",
]
