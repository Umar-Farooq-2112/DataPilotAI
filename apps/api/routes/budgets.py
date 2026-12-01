"""Budgets API (SPEC-014 R2): `GET`/`PUT /v1/budgets`, `DELETE /v1/budgets/{id}`."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import AuthenticatedUser, require_admin, tenant_db_session
from apps.api.errors import ApiError
from core.observability import budgets as budgets_service
from core.observability.budgets import BudgetIn, BudgetNotFound, BudgetPeriod, BudgetScope
from core.observability.models import Budget

router = APIRouter(tags=["budgets"], dependencies=[Depends(require_admin)])

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]
UserDep = Annotated[AuthenticatedUser, Depends(require_admin)]


class BudgetOut(BaseModel):
    id: str
    scope: BudgetScope
    agent_id: str | None
    period: BudgetPeriod
    limit_usd: float
    warn_pct: int
    enabled: bool
    spend_usd: float

    @classmethod
    async def from_model(cls, session: AsyncSession, row: Budget) -> BudgetOut:
        spend = await budgets_service.period_spend(session, row, now=datetime.now(UTC))
        return cls(
            id=row.id,
            scope=row.scope,  # type: ignore[arg-type]
            agent_id=row.agent_id,
            period=row.period,  # type: ignore[arg-type]
            limit_usd=float(row.limit_usd),
            warn_pct=row.warn_pct,
            enabled=row.enabled,
            spend_usd=spend,
        )


@router.get("/v1/budgets", response_model=list[BudgetOut])
async def list_budgets_route(session: SessionDep) -> list[BudgetOut]:
    rows = await budgets_service.list_budgets(session)
    return [await BudgetOut.from_model(session, row) for row in rows]


@router.put("/v1/budgets", response_model=BudgetOut)
async def upsert_budget_route(data: BudgetIn, session: SessionDep, user: UserDep) -> BudgetOut:
    row = await budgets_service.upsert_budget(session, data, actor=user.id)
    return await BudgetOut.from_model(session, row)


@router.delete("/v1/budgets/{budget_id}", status_code=204)
async def delete_budget_route(budget_id: str, session: SessionDep, user: UserDep) -> None:
    try:
        await budgets_service.delete_budget(session, budget_id, actor=user.id)
    except BudgetNotFound as exc:
        raise ApiError(404, "not_found", f"budget {budget_id!r} not found") from exc


__all__ = ["router"]
