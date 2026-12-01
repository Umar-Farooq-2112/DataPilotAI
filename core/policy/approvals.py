"""Approval CRUD (SPEC-009 R5/R10): create, fetch, list, decide and expire `approvals` rows.

The *step*'s own suspend/resume/timeout is the generic engine primitive (`core/engine/service.py`,
SPEC-007 R9) keyed off `steps.suspend_expires_at`; this module keeps the `approvals` row itself
(what the API and UI read) in sync with it, and is the one place that writes to that row.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.audit import record_audit
from core.common.ids import new_id
from core.common.tenancy import tenant_select
from core.policy.models import Approval

Decision = Literal["approve", "reject"]


class ApprovalNotFound(LookupError):
    pass


class ApprovalNotPending(RuntimeError):
    """Raised by `decide` when the approval is no longer `pending` and the requested decision
    differs from what was already recorded (R5 AC5: a conflicting `decide` is `409`; a repeated
    identical one is a no-op)."""


async def create_approval(
    session: AsyncSession,
    *,
    run_id: str,
    step_id: str,
    action: dict[str, Any],
    preview: dict[str, Any],
    timeout_seconds: int,
) -> Approval:
    approval = Approval(
        id=new_id("apr"),
        run_id=run_id,
        step_id=step_id,
        action=action,
        preview=preview,
        status="pending",
        expires_at=datetime.now(UTC) + timedelta(seconds=timeout_seconds),
    )
    session.add(approval)
    await session.flush()
    return approval


async def create_auto_approval(
    session: AsyncSession,
    *,
    run_id: str,
    step_id: str,
    action: dict[str, Any],
    preview: dict[str, Any],
) -> Approval:
    """SPEC-012 R6: a practice run never waits for a human; the row is inserted already
    `approved`, `decided_by='system:practice'`, `reason='practice run'` so the report can still
    show every preview, rule check and policy reason exactly as a normal approval would (R7 "would
    have required approval")."""
    now = datetime.now(UTC)
    approval = Approval(
        id=new_id("apr"),
        run_id=run_id,
        step_id=step_id,
        action=action,
        preview=preview,
        status="approved",
        decided_by="system:practice",
        decided_at=now,
        reason="practice run",
        expires_at=now,
    )
    session.add(approval)
    await session.flush()
    return approval


async def get_approval(session: AsyncSession, approval_id: str) -> Approval:
    result = await session.execute(tenant_select(Approval).where(Approval.id == approval_id))
    approval = result.scalars().first()
    if approval is None:
        raise ApprovalNotFound(approval_id)
    return approval


async def list_approvals(
    session: AsyncSession,
    *,
    status: str | None = None,
    run_id: str | None = None,
    limit: int = 50,
    before_id: str | None = None,
) -> list[Approval]:
    query = tenant_select(Approval).order_by(Approval.created_at.desc(), Approval.id.desc())
    if status is not None:
        query = query.where(Approval.status == status)
    if run_id is not None:
        query = query.where(Approval.run_id == run_id)
    if before_id is not None:
        cursor_row = await session.get(Approval, before_id)
        if cursor_row is not None:
            query = query.where(Approval.created_at < cursor_row.created_at)
    result = await session.execute(query.limit(limit))
    return list(result.scalars().all())


@dataclass(frozen=True)
class DecideResult:
    approval: Approval
    already_decided: bool


async def decide(
    session: AsyncSession,
    approval_id: str,
    *,
    decision: Decision,
    reason: str | None,
    decided_by: str,
) -> DecideResult:
    """R5 AC5: only on `pending` approvals; idempotent for a repeated identical decision; a
    conflicting one raises `ApprovalNotPending` (-> `409`)."""
    approval = await get_approval(session, approval_id)
    if approval.status != "pending":
        recorded = "approve" if approval.status == "approved" else "reject"
        if recorded == decision:
            return DecideResult(approval=approval, already_decided=True)
        raise ApprovalNotPending(
            f"approval {approval_id} is already {approval.status}, cannot {decision}"
        )

    approval.status = "approved" if decision == "approve" else "rejected"
    approval.decided_by = decided_by
    approval.decided_at = datetime.now(UTC)
    approval.reason = reason
    await record_audit(
        session,
        actor=decided_by,
        action=f"approval.{decision}",
        subject_type="approval",
        subject_id=approval.id,
        details={"run_id": approval.run_id, "step_id": approval.step_id, "reason": reason},
    )
    return DecideResult(approval=approval, already_decided=False)


async def mark_superseded(session: AsyncSession, approval_id: str) -> None:
    """R6.2: when the affected rows changed between preview and apply and a **new** approval is
    created, the old one (already `approved`) is marked `superseded` in its `reason`, not its
    `status` (the `approvals.status` check constraint has no `superseded` value)."""
    approval = await get_approval(session, approval_id)
    approval.reason = "superseded"


async def expire_overdue(session: AsyncSession) -> list[Approval]:
    """Scheduler job (R5): marks every overdue `pending` approval `expired`. The matching step's
    own timeout is signalled independently by `core.engine.service.check_suspension_timeouts`
    (both use the same `expires_at`/`suspend_expires_at` wall-clock deadline)."""
    overdue = (
        (
            await session.execute(
                select(Approval).where(
                    Approval.status == "pending", Approval.expires_at <= datetime.now(UTC)
                )
            )
        )
        .scalars()
        .all()
    )
    for approval in overdue:
        approval.status = "expired"
    return list(overdue)


async def reject_for_run_cancel(session: AsyncSession, run_id: str) -> list[Approval]:
    """R5: cancelling a run rejects its pending approvals with reason `run_cancelled`."""
    pending = (
        (
            await session.execute(
                select(Approval).where(Approval.run_id == run_id, Approval.status == "pending")
            )
        )
        .scalars()
        .all()
    )
    for approval in pending:
        approval.status = "rejected"
        approval.reason = "run_cancelled"
        approval.decided_by = "system:run_cancel"
        approval.decided_at = datetime.now(UTC)
    return list(pending)


__all__ = [
    "Decision",
    "DecideResult",
    "ApprovalNotFound",
    "ApprovalNotPending",
    "create_approval",
    "create_auto_approval",
    "get_approval",
    "list_approvals",
    "decide",
    "mark_superseded",
    "expire_overdue",
    "reject_for_run_cancel",
]
