"""Step materialization (R3/R8): creating the next step(s) after one finishes, or finishing the
run, all in the same transaction that records the finishing step's output (R3's "in one
transaction").

`for_each` (R8) is the one case where "next step" isn't a simple graph lookup: the loop runs
sequentially, one body step per item, and the engine (not the `for_each` block) drives the
expansion using the `items` list it resolves itself (mirroring what `ForEachBlock.run` already
validated) and an accumulator kept on the `for_each` step's own `output` column (`{"items": [...],
"results": [...]}` — never exposed to a user expression: static validation only ever allows
`results` as a second path segment on a `for_each` node, so the extra `items` key is inert).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.common import events
from core.common.ids import new_id
from core.common.tenancy import get_tenant_id
from core.engine.errors import RunLimitExceeded, ValidationFailed, error_payload
from core.engine.graph import WorkflowGraph
from core.engine.models import Run, Step, StepQueueEntry
from core.engine.storage import inline_byte_size, payload_key, put_payload
from core.llm_gateway.models import CostEntry
from core.observability import metrics
from core.observability.logging import get_logger
from core.practice.config import practice_limit_items
from core.workflows import expressions
from core.workflows.models import Agent

logger = get_logger("datapilot.engine.materialize")


async def _apply_step_cost_and_check_budget(session: AsyncSession, *, run: Run, step: Step) -> None:
    """SPEC-014 R1/R2: `step.cost_usd`/`run.cost_usd` were never actually maintained before this
    spec (the columns existed from SPEC-007 but nothing wrote them) -- recomputed here, once per
    finished step, from the cost ledger itself (the source of truth every LLM call already wrote
    to in its own committed transaction), so `GET /v1/costs/runs/{id}`'s per-step sums always equal
    the run's `cost_usd` (AC3). Then checks the workflow's `budget.max_usd_per_run` (R2): exceeding
    it sets `over_budget` and logs a `run.over_budget` event exactly once per run."""
    step_total = (
        await session.execute(
            select(func.coalesce(func.sum(CostEntry.usd), 0)).where(CostEntry.step_id == step.id)
        )
    ).scalar_one()
    step.cost_usd = step_total
    run_total = (
        await session.execute(
            select(func.coalesce(func.sum(CostEntry.usd), 0)).where(CostEntry.run_id == run.id)
        )
    ).scalar_one()
    run.cost_usd = run_total

    budget_cfg = (run.definition or {}).get("budget") or {}
    limit = budget_cfg.get("max_usd_per_run")
    if limit is not None and float(run_total) > float(limit) and not run.over_budget:
        run.over_budget = True
        logger.info(f"run.over_budget run_id={run.id} cost_usd={float(run_total)} limit={limit}")


def _record_run_finished_metric(run: Run) -> None:
    metrics.runs_total.add(1, {"kind": run.kind, "mode": run.mode, "status": run.status})
    if run.started_at is not None and run.ended_at is not None:
        duration = (run.ended_at - run.started_at).total_seconds()
        metrics.run_duration_seconds.record(duration, {"kind": run.kind, "mode": run.mode})


async def _delete_queue_row(session: AsyncSession, step_id: str) -> None:
    await session.execute(sa_delete(StepQueueEntry).where(StepQueueEntry.step_id == step_id))


async def store_payload(
    run_id: str, step_id: str, kind: str, value: dict[str, Any], *, max_inline_bytes: int
) -> tuple[dict[str, Any] | None, str | None]:
    """Returns `(inline, ref)`; exactly one is not `None` (R1/AC13)."""
    if inline_byte_size(value) <= max_inline_bytes:
        return value, None
    key = payload_key(run_id, step_id, kind)
    await put_payload(key, value)
    return None, key


def _new_item_index(parent_item_index: int | None) -> int | None:
    return parent_item_index


async def _enqueue_step(
    session: AsyncSession,
    *,
    run: Run,
    node_id: str,
    node_type: str,
    parent_step_id: str | None,
    item_index: int | None,
    input_payload: dict[str, Any],
    max_attempts: int,
    max_inline_bytes: int,
) -> Step:
    step_id = new_id("stp")
    inline, ref = await store_payload(
        run.id, step_id, "input", input_payload, max_inline_bytes=max_inline_bytes
    )
    step = Step(
        id=step_id,
        tenant_id=get_tenant_id(),
        run_id=run.id,
        node_id=node_id,
        node_type=node_type,
        item_index=item_index,
        attempt=1,
        status="pending",
        parent_step_id=parent_step_id,
        input=inline,
        input_ref=ref,
        max_attempts=max_attempts,
    )
    session.add(step)
    await session.flush()
    session.add(
        StepQueueEntry(
            id=new_id("q"),
            tenant_id=get_tenant_id(),
            step_id=step.id,
            ready_at=datetime.now(UTC),
        )
    )
    return step


async def _finish_run(
    session: AsyncSession, run: Run, *, status: str, error_code: str | None, error: str | None
) -> None:
    run.status = status
    run.ended_at = datetime.now(UTC)
    run.error_code = error_code
    run.error = error
    _record_run_finished_metric(run)
    # Drop any queue rows left behind for steps that will never run (defensive: normally none).
    pending_step_ids = select(Step.id).where(Step.run_id == run.id, Step.status == "pending")
    await session.execute(
        sa_delete(StepQueueEntry).where(StepQueueEntry.step_id.in_(pending_step_ids))
    )
    if status == "failed":
        await _publish_run_failed(session, run, error_code=error_code)
    await _notify_run_finished(session, run)


async def _publish_run_failed(session: AsyncSession, run: Run, *, error_code: str | None) -> None:
    """SPEC-010 R8: "Run failed: <agent> (<error code>)" with a link to the run; only for agent
    runs (internal platform runs — analysis/build/suggest/tool — have no agent to name). Never
    raises: a notification-side failure must never affect the run's own completion."""
    if run.agent_id is None:
        return
    try:
        agent = await session.get(Agent, run.agent_id)
        agent_name = agent.name if agent is not None else run.agent_id
        await events.publish(
            "run.failed",
            {
                "tenant_id": get_tenant_id(),
                "run_id": run.id,
                "title": f"Run failed: {agent_name} ({error_code or 'internal_error'})",
                "message": f"Run {run.id} failed with {error_code or 'internal_error'}",
                "link": f"/runs/{run.id}",
            },
        )
    except Exception:  # noqa: BLE001 - never let the notification side-channel fail a run
        pass


async def _notify_run_finished(session: AsyncSession, run: Run) -> None:
    """SPEC-012 R6/R10: builds the practice report and drops the scratch copy once a practice
    run reaches a terminal status; a no-op for a `live` run."""
    from core.common.settings import get_settings
    from core.practice.hooks import on_run_finished

    await on_run_finished(session, run, settings=get_settings())


async def _remaining_steps(session: AsyncSession, run_id: str) -> int:
    result = await session.execute(
        select(func.count(Step.id)).where(
            Step.run_id == run_id, Step.status.in_(("pending", "running", "waiting_approval"))
        )
    )
    return int(result.scalar_one())


def _resolve_for_each_items(
    graph: WorkflowGraph, node_id: str, context: dict[str, Any]
) -> list[Any]:
    entry = graph.node(node_id)
    items_path = entry.config.get("items")
    assert isinstance(items_path, str)
    ast = expressions.parse(items_path)
    value = expressions.evaluate(ast, context)
    if not isinstance(value, list):
        raise ValidationFailed(f"'items' must resolve to a list, got {type(value).__name__}")
    return value


async def materialize_success(
    session: AsyncSession,
    *,
    run: Run,
    graph: WorkflowGraph,
    step: Step,
    output: dict[str, Any],
    branch: str | None,
    ancestor_context: dict[str, Any],
    max_inline_bytes: int,
    max_attempts: int,
) -> None:
    """R3/R8: called with `step` already marked `succeeded` (and its output stored) in the same
    uncommitted transaction. Creates whatever comes next, or finishes the run."""
    await _apply_step_cost_and_check_budget(session, run=run, step=step)
    await _delete_queue_row(session, step.id)
    inline, ref = await store_payload(
        run.id, step.id, "output", output, max_inline_bytes=max_inline_bytes
    )
    step.output = inline
    step.output_ref = ref
    step.branch = branch

    if run.cancel_requested:
        # R10/AC9: a running step finishes its attempt, but its result is discarded — no further
        # steps are created. The run becomes `cancelled` once nothing else is still running.
        await _maybe_finish_cancelled_run(session, run)
        return

    node_entry = graph.node(step.node_id)

    if node_entry.type == "for_each":
        items = _resolve_for_each_items(graph, step.node_id, ancestor_context)
        practice_extra: dict[str, Any] = {}
        if run.mode == "practice":
            limit = practice_limit_items(run)
            if limit is not None and len(items) > limit:
                practice_extra["estimated_total"] = len(items)
                items = items[:limit]
        step.output = {"items": items, "results": [None] * len(items), **practice_extra}
        step.output_ref = None
        if items:
            each_target = graph.each_edge_target(step.node_id)
            if each_target is None:
                raise ValidationFailed(f"for_each node {step.node_id!r} has no 'each' edge")
            await _enqueue_step(
                session,
                run=run,
                node_id=each_target,
                node_type=graph.node(each_target).type,
                parent_step_id=step.id,
                item_index=0,
                input_payload=ancestor_context,
                max_attempts=max_attempts,
                max_inline_bytes=max_inline_bytes,
            )
        else:
            await _advance_for_each_done(
                session,
                run=run,
                graph=graph,
                for_each_step=step,
                ancestor_context=ancestor_context,
                max_inline_bytes=max_inline_bytes,
                max_attempts=max_attempts,
            )
        await _check_run_limits(session, run)
        return

    next_node_id = graph.next_node_id(step.node_id, branch=branch)

    if next_node_id is None:
        if step.item_index is not None:
            await _on_item_chain_end(
                session,
                run=run,
                graph=graph,
                ending_step=step,
                max_inline_bytes=max_inline_bytes,
                max_attempts=max_attempts,
            )
        else:
            remaining = await _remaining_steps(session, run.id)
            if remaining == 0:
                await _finish_run(session, run, status="succeeded", error_code=None, error=None)
        await _check_run_limits(session, run)
        return

    child_context = dict(ancestor_context)
    child_context[step.node_id] = step.output if step.output is not None else {}
    await _enqueue_step(
        session,
        run=run,
        node_id=next_node_id,
        node_type=graph.node(next_node_id).type,
        parent_step_id=step.id,
        item_index=_new_item_index(step.item_index),
        input_payload=child_context,
        max_attempts=max_attempts,
        max_inline_bytes=max_inline_bytes,
    )
    await _check_run_limits(session, run)


async def _find_governing_for_each(session: AsyncSession, step: Step) -> Step | None:
    current = step
    seen: set[str] = set()
    while current.parent_step_id is not None and current.parent_step_id not in seen:
        seen.add(current.parent_step_id)
        parent = await session.get(Step, current.parent_step_id)
        if parent is None:
            return None
        if parent.node_type == "for_each" and current.parent_step_id == parent.id:
            return parent
        current = parent
    return None


async def _on_item_chain_end(
    session: AsyncSession,
    *,
    run: Run,
    graph: WorkflowGraph,
    ending_step: Step,
    max_inline_bytes: int,
    max_attempts: int,
) -> None:
    for_each_step = await _find_governing_for_each(session, ending_step)
    if for_each_step is None:
        # Defensive: item_index set with no governing for_each shouldn't happen for a validated
        # workflow; fail closed rather than silently losing the item's result.
        raise ValidationFailed("item chain ended with no governing for_each ancestor")

    state = for_each_step.output or {}
    items: list[Any] = state.get("items", [])
    results: list[Any] = list(state.get("results", [None] * len(items)))
    index = ending_step.item_index
    assert index is not None
    if index < len(results):
        results[index] = ending_step.output if ending_step.output is not None else {}
    extra = {"estimated_total": state["estimated_total"]} if "estimated_total" in state else {}
    for_each_step.output = {"items": items, "results": results, **extra}

    next_index = index + 1
    if next_index < len(items):
        each_target = graph.each_edge_target(for_each_step.node_id)
        assert each_target is not None
        parent_ancestor_context = await _rebuild_pre_loop_context(session, for_each_step)
        await _enqueue_step(
            session,
            run=run,
            node_id=each_target,
            node_type=graph.node(each_target).type,
            parent_step_id=for_each_step.id,
            item_index=next_index,
            input_payload=parent_ancestor_context,
            max_attempts=max_attempts,
            max_inline_bytes=max_inline_bytes,
        )
    else:
        parent_ancestor_context = await _rebuild_pre_loop_context(session, for_each_step)
        await _advance_for_each_done(
            session,
            run=run,
            graph=graph,
            for_each_step=for_each_step,
            ancestor_context=parent_ancestor_context,
            max_inline_bytes=max_inline_bytes,
            max_attempts=max_attempts,
        )


async def _rebuild_pre_loop_context(session: AsyncSession, for_each_step: Step) -> dict[str, Any]:
    """The context every item's first body step receives (R4): everything visible to the
    `for_each` step itself, i.e. its own `input` (trigger + ancestor outputs up to, but not
    including, the loop)."""
    from core.engine.storage import get_payload

    if for_each_step.input is not None:
        return dict(for_each_step.input)
    if for_each_step.input_ref is not None:
        return await get_payload(for_each_step.input_ref)
    return {}


async def _advance_for_each_done(
    session: AsyncSession,
    *,
    run: Run,
    graph: WorkflowGraph,
    for_each_step: Step,
    ancestor_context: dict[str, Any],
    max_inline_bytes: int,
    max_attempts: int,
) -> None:
    done_target = graph.done_edge_target(for_each_step.node_id)
    if done_target is None:
        remaining = await _remaining_steps(session, run.id)
        if remaining == 0:
            await _finish_run(session, run, status="succeeded", error_code=None, error=None)
        return
    child_context = dict(ancestor_context)
    child_context[for_each_step.node_id] = for_each_step.output or {"results": []}
    await _enqueue_step(
        session,
        run=run,
        node_id=done_target,
        node_type=graph.node(done_target).type,
        parent_step_id=for_each_step.id,
        item_index=None,
        input_payload=child_context,
        max_attempts=max_attempts,
        max_inline_bytes=max_inline_bytes,
    )


async def _maybe_finish_cancelled_run(session: AsyncSession, run: Run) -> None:
    remaining = (
        await session.execute(
            select(func.count(Step.id)).where(Step.run_id == run.id, Step.status == "running")
        )
    ).scalar_one()
    if remaining == 0 and run.status != "cancelled":
        run.status = "cancelled"
        run.ended_at = datetime.now(UTC)
        run.error_code = "cancelled"
        _record_run_finished_metric(run)
        await _notify_run_finished(session, run)


async def _check_run_limits(session: AsyncSession, run: Run) -> None:
    from core.common.settings import get_settings

    settings = get_settings()
    total_steps = (
        await session.execute(select(func.count(Step.id)).where(Step.run_id == run.id))
    ).scalar_one()
    if total_steps > settings.run_max_steps:
        await _finish_run(
            session,
            run,
            status="failed",
            error_code="run_limit_exceeded",
            error=f"run exceeded {settings.run_max_steps} steps",
        )
        return
    if run.started_at is not None:
        elapsed = (datetime.now(UTC) - run.started_at).total_seconds()
        if elapsed > settings.run_max_duration_seconds:
            await _finish_run(
                session,
                run,
                status="failed",
                error_code="run_limit_exceeded",
                error=f"run exceeded {settings.run_max_duration_seconds}s",
            )


async def materialize_failure(
    session: AsyncSession, *, run: Run, step: Step, exc: BaseException
) -> None:
    """A step failed with no attempts left (R3/R6): fail the run and drop its pending queue."""
    await _apply_step_cost_and_check_budget(session, run=run, step=step)
    await _delete_queue_row(session, step.id)
    payload = error_payload(exc)
    step.error = payload["message"]
    if run.cancel_requested:
        await _maybe_finish_cancelled_run(session, run)
        return
    await _finish_run(
        session, run, status="failed", error_code=payload["code"], error=payload["message"]
    )


__all__ = [
    "materialize_success",
    "materialize_failure",
    "store_payload",
    "RunLimitExceeded",
]
