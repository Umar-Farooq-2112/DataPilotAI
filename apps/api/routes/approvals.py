"""Approvals API (SPEC-009 R10): list, detail, decide."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import (
    AuthenticatedUser,
    require_admin,
    require_not_mcp_only_mode,
    tenant_db_session,
)
from apps.api.errors import ApiError
from core.engine import service as engine_service
from core.policy import approvals as approvals_service
from core.policy.models import Approval

router = APIRouter(tags=["approvals"], dependencies=[Depends(require_not_mcp_only_mode)])

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]
UserDep = Annotated[AuthenticatedUser, Depends(require_admin)]


class ApprovalOut(BaseModel):
    id: str
    run_id: str
    step_id: str
    action: dict[str, Any]
    preview: dict[str, Any]
    status: str
    decided_by: str | None
    decided_at: datetime | None
    reason: str | None
    expires_at: datetime
    created_at: datetime

    @classmethod
    def from_model(cls, approval: Approval) -> ApprovalOut:
        return cls(
            id=approval.id,
            run_id=approval.run_id,
            step_id=approval.step_id,
            action=approval.action,
            preview=approval.preview,
            status=approval.status,
            decided_by=approval.decided_by,
            decided_at=approval.decided_at,
            reason=approval.reason,
            expires_at=approval.expires_at,
            created_at=approval.created_at,
        )


class DecideBody(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str | None = None


@router.get(
    "/v1/approvals", response_model=list[ApprovalOut], dependencies=[Depends(require_admin)]
)
async def list_approvals_route(
    session: SessionDep,
    status: str | None = None,
    run_id: str | None = None,
    before_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ApprovalOut]:
    rows = await approvals_service.list_approvals(
        session, status=status, run_id=run_id, before_id=before_id, limit=limit
    )
    return [ApprovalOut.from_model(r) for r in rows]


async def _get_or_404(session: AsyncSession, approval_id: str) -> Approval:
    try:
        return await approvals_service.get_approval(session, approval_id)
    except approvals_service.ApprovalNotFound as exc:
        raise ApiError(404, "not_found", f"approval {approval_id!r} not found") from exc


@router.get(
    "/v1/approvals/{approval_id}",
    response_model=ApprovalOut,
    dependencies=[Depends(require_admin)],
)
async def get_approval_route(approval_id: str, session: SessionDep) -> ApprovalOut:
    return ApprovalOut.from_model(await _get_or_404(session, approval_id))


@router.post(
    "/v1/approvals/{approval_id}/decide",
    response_model=ApprovalOut,
    dependencies=[Depends(require_admin)],
)
async def decide_approval_route(
    approval_id: str, body: DecideBody, session: SessionDep, user: UserDep
) -> ApprovalOut:
    await _get_or_404(session, approval_id)
    try:
        result = await approvals_service.decide(
            session,
            approval_id,
            decision=body.decision,
            reason=body.reason,
            decided_by=user.id,
        )
    except approvals_service.ApprovalNotPending as exc:
        raise ApiError(409, "conflict", str(exc)) from exc

    if not result.already_decided:
        await engine_service.signal(
            session,
            result.approval.step_id,
            {
                "decision": body.decision,
                "approval_id": approval_id,
                "decided_by": user.id,
                "reason": body.reason,
            },
        )
    return ApprovalOut.from_model(result.approval)


__all__ = ["router"]
