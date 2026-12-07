"""Runs API (R13): list/get runs, a step's resolved payload, and cancel."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import (
    DEFAULT_ACTOR,
    require_admin,
    require_not_mcp_only_mode,
    tenant_db_session,
)
from apps.api.errors import ApiError
from core.common.audit import record_audit
from core.common.tenancy import get_tenant_id
from core.engine import service as engine_service
from core.engine.models import Run, Step, StepAttempt
from core.engine.storage import get_payload
from core.policy.approvals import list_approvals, reject_for_run_cancel
from core.undo.service import UndoNotApplied, get_undo_plan

router = APIRouter(
    tags=["runs"], dependencies=[Depends(require_admin), Depends(require_not_mcp_only_mode)]
)

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]


class RunOut(BaseModel):
    id: str
    kind: str
    agent_id: str | None
    workflow_id: str | None
    mode: str
    trigger_type: str
    status: str
    cost_usd: float
    over_budget: bool
    started_at: datetime | None
    ended_at: datetime | None
    error_code: str | None
    error: str | None

    @classmethod
    def from_model(cls, run: Run) -> RunOut:
        return cls(
            id=run.id,
            kind=run.kind,
            agent_id=run.agent_id,
            workflow_id=run.workflow_id,
            mode=run.mode,
            trigger_type=run.trigger_type,
            status=run.status,
            cost_usd=float(run.cost_usd),
            over_budget=run.over_budget,
            started_at=run.started_at,
            ended_at=run.ended_at,
            error_code=run.error_code,
            error=run.error,
        )


class StepAttemptOut(BaseModel):
    attempt: int
    worker_id: str | None
    started_at: datetime | None
    ended_at: datetime | None
    outcome: str | None
    error: dict[str, Any] | None

    @classmethod
    def from_model(cls, attempt: StepAttempt) -> StepAttemptOut:
        return cls(
            attempt=attempt.attempt,
            worker_id=attempt.worker_id,
            started_at=attempt.started_at,
            ended_at=attempt.ended_at,
            outcome=attempt.outcome,
            error=attempt.error,
        )


class ApprovalSummaryOut(BaseModel):
    id: str
    status: str


class UndoSummaryOut(BaseModel):
    none: int
    undone: int
    conflict: int


class StepOut(BaseModel):
    id: str
    parent_step_id: str | None
    node_id: str
    node_type: str
    item_index: int | None
    attempt: int
    status: str
    branch: str | None
    cost_usd: float
    started_at: datetime | None
    ended_at: datetime | None
    error: str | None
    has_input: bool
    has_output: bool
    attempts: list[StepAttemptOut]
    approval: ApprovalSummaryOut | None = None
    undo: UndoSummaryOut | None = None

    @classmethod
    def from_model(
        cls,
        step: Step,
        attempts: list[StepAttempt],
        *,
        approval: ApprovalSummaryOut | None = None,
        undo: UndoSummaryOut | None = None,
    ) -> StepOut:
        return cls(
            id=step.id,
            parent_step_id=step.parent_step_id,
            node_id=step.node_id,
            node_type=step.node_type,
            item_index=step.item_index,
            attempt=step.attempt,
            status=step.status,
            branch=step.branch,
            cost_usd=float(step.cost_usd),
            started_at=step.started_at,
            ended_at=step.ended_at,
            error=step.error,
            has_input=step.input is not None or step.input_ref is not None,
            has_output=step.output is not None or step.output_ref is not None,
            attempts=[StepAttemptOut.from_model(a) for a in attempts],
            approval=approval,
            undo=undo,
        )


class RunDetailOut(BaseModel):
    run: RunOut
    steps: list[StepOut]
    total_cost_usd: float


class PayloadOut(BaseModel):
    payload: dict[str, Any]


@router.get("/v1/runs", response_model=list[RunOut])
async def list_runs_route(
    session: SessionDep,
    agent_id: str | None = None,
    status: str | None = None,
    mode: str | None = None,
    kind: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[RunOut]:
    stmt = select(Run).where(Run.tenant_id == get_tenant_id())
    if agent_id is not None:
        stmt = stmt.where(Run.agent_id == agent_id)
    if status is not None:
        stmt = stmt.where(Run.status == status)
    if mode is not None:
        stmt = stmt.where(Run.mode == mode)
    if kind is not None:
        stmt = stmt.where(Run.kind == kind)
    stmt = stmt.order_by(Run.created_at.desc()).limit(limit)
    result = await session.execute(stmt)
    return [RunOut.from_model(r) for r in result.scalars().all()]


async def _get_run_or_404(session: AsyncSession, run_id: str) -> Run:
    run = await session.get(Run, run_id)
    if run is None or run.tenant_id != get_tenant_id():
        raise ApiError(404, "not_found", f"run {run_id!r} not found")
    return run


@router.get("/v1/runs/{run_id}", response_model=RunDetailOut)
async def get_run_route(run_id: str, session: SessionDep) -> RunDetailOut:
    run = await _get_run_or_404(session, run_id)
    steps = (
        (await session.execute(select(Step).where(Step.run_id == run_id).order_by(Step.created_at)))
        .scalars()
        .all()
    )
    attempts_by_step: dict[str, list[StepAttempt]] = {}
    if steps:
        attempt_rows = (
            (
                await session.execute(
                    select(StepAttempt)
                    .where(StepAttempt.step_id.in_([s.id for s in steps]))
                    .order_by(StepAttempt.attempt)
                )
            )
            .scalars()
            .all()
        )
        for attempt in attempt_rows:
            attempts_by_step.setdefault(attempt.step_id, []).append(attempt)

    total_cost = float(run.cost_usd) + sum(float(s.cost_usd) for s in steps)
    approvals_by_step = {
        a.step_id: a for a in await list_approvals(session, run_id=run_id, limit=200)
    }
    step_outs = []
    for step in steps:
        approval_summary = None
        undo_summary = None
        match = approvals_by_step.get(step.id)
        if match is not None:
            approval_summary = ApprovalSummaryOut(id=match.id, status=match.status)
        if step.node_type == "db_write":
            try:
                plan = await get_undo_plan(session, step.id)
                undo_summary = UndoSummaryOut(
                    none=plan.none, undone=plan.undone, conflict=plan.conflict
                )
            except UndoNotApplied:
                undo_summary = None
        step_outs.append(
            StepOut.from_model(
                step,
                attempts_by_step.get(step.id, []),
                approval=approval_summary,
                undo=undo_summary,
            )
        )

    return RunDetailOut(
        run=RunOut.from_model(run),
        steps=step_outs,
        total_cost_usd=total_cost,
    )


@router.get("/v1/steps/{step_id}/payload/{kind}", response_model=PayloadOut)
async def get_step_payload_route(
    step_id: str, kind: Literal["input", "output"], session: SessionDep
) -> PayloadOut:
    step = await session.get(Step, step_id)
    if step is None or step.tenant_id != get_tenant_id():
        raise ApiError(404, "not_found", f"step {step_id!r} not found")
    inline = step.input if kind == "input" else step.output
    ref = step.input_ref if kind == "input" else step.output_ref
    if inline is not None:
        return PayloadOut(payload=inline)
    if ref is not None:
        return PayloadOut(payload=await get_payload(ref))
    return PayloadOut(payload={})


@router.post("/v1/runs/{run_id}/cancel", response_model=RunOut)
async def cancel_run_route(run_id: str, session: SessionDep) -> RunOut:
    await _get_run_or_404(session, run_id)
    run = await engine_service.cancel_run(session, run_id, "cancelled by user")
    rejected = await reject_for_run_cancel(session, run_id)
    if rejected:
        await session.commit()
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="run.cancel",
        subject_type="run",
        subject_id=run_id,
        details={},
    )
    return RunOut.from_model(run)
