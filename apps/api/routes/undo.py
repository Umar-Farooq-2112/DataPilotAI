"""Undo API (SPEC-009 R10): plan and execute undo for one write step."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import require_admin, tenant_db_session
from apps.api.errors import ApiError
from core.common.audit import record_audit
from core.common.db import get_session_factory
from core.common.secrets import get_secrets_store
from core.common.settings import get_settings
from core.engine.models import Step
from core.undo import service as undo_service

router = APIRouter(tags=["undo"], dependencies=[Depends(require_admin)])

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]
DEFAULT_ACTOR = "system:api"


class UndoPlanOut(BaseModel):
    step_id: str
    none: int
    undone: int
    conflict: int
    total: int


class UndoConfirmBody(BaseModel):
    confirm: bool


class UndoResultOut(BaseModel):
    undone: int
    conflicts: list[dict[str, Any]]


async def _get_step_or_404(session: AsyncSession, step_id: str) -> Step:
    step = await session.get(Step, step_id)
    if step is None:
        raise ApiError(404, "not_found", f"step {step_id!r} not found")
    return step


@router.get("/v1/steps/{step_id}/undo", response_model=UndoPlanOut)
async def get_undo_plan_route(step_id: str, session: SessionDep) -> UndoPlanOut:
    await _get_step_or_404(session, step_id)
    try:
        plan = await undo_service.get_undo_plan(session, step_id)
    except undo_service.UndoNotApplied as exc:
        raise ApiError(409, "conflict", f"step {step_id!r} was never applied") from exc
    return UndoPlanOut(
        step_id=plan.step_id,
        none=plan.none,
        undone=plan.undone,
        conflict=plan.conflict,
        total=plan.total,
    )


@router.post("/v1/steps/{step_id}/undo", response_model=UndoResultOut)
async def undo_step_route(
    step_id: str, body: UndoConfirmBody, session: SessionDep
) -> UndoResultOut:
    await _get_step_or_404(session, step_id)
    if not body.confirm:
        raise ApiError(400, "validation_failed", "confirm must be true")
    try:
        await undo_service.get_undo_plan(session, step_id)
    except undo_service.UndoNotApplied as exc:
        raise ApiError(409, "conflict", f"step {step_id!r} was never applied") from exc
    try:
        await undo_service.check_undo_order(session, step_id)
    except undo_service.UndoOrderConflict as exc:
        raise ApiError(
            409,
            "undo_order",
            f"undo the later steps first (blocked by step {exc.blocking_step_id})",
        ) from exc

    settings = get_settings()
    outcome = await undo_service.apply_undo(
        get_session_factory(),
        get_secrets_store(),
        step_id=step_id,
        batch_size=settings.undo_batch_size,
    )
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="step.undo",
        subject_type="step",
        subject_id=step_id,
        details={"undone": outcome.undone, "conflicts": len(outcome.conflicts)},
    )
    return UndoResultOut(undone=outcome.undone, conflicts=outcome.conflicts)


__all__ = ["router"]
