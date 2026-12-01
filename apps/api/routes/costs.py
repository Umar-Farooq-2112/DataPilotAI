"""Costs API (SPEC-014 R1): `GET /v1/costs`, `/v1/costs/summary`, `/v1/costs/runs/{id}`. Every
route needs `require_admin` (v1 has exactly one admin user, so this is the whole access check)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import require_admin, tenant_db_session
from apps.api.errors import ApiError
from apps.api.routes.budgets import BudgetOut
from core.observability import budgets as budgets_service
from core.observability import costs as costs_service
from core.observability.costs import CostGroup, GroupBy, InvalidRange

router = APIRouter(tags=["costs"], dependencies=[Depends(require_admin)])

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]


class CostsOut(BaseModel):
    total_usd: float
    calls: int
    tokens_in: int
    tokens_out: int
    cached_tokens: int
    groups: list[CostGroup]


@router.get("/v1/costs", response_model=CostsOut)
async def get_costs(
    session: SessionDep,
    group_by: GroupBy = "model",
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    mode: str | None = None,
) -> CostsOut:
    now = datetime.now(UTC)
    start = from_ or (now.replace(hour=0, minute=0, second=0, microsecond=0))
    end = to or now
    try:
        result = await costs_service.query_costs(
            session,
            group_by=group_by,
            start=start,
            end=end,
            agent_id=agent_id,
            run_id=run_id,
            mode=mode,
        )
    except InvalidRange as exc:
        raise ApiError(422, "invalid_range", str(exc)) from exc
    return CostsOut(**result.model_dump())


class SummaryOut(BaseModel):
    today_usd: float
    last_7d_usd: float
    last_30d_usd: float
    month_to_date_usd: float
    top_agents: list[CostGroup]
    top_models: list[CostGroup]
    budgets: list[BudgetOut]
    price_coverage_warnings: list[costs_service.PriceCoverageWarning]


@router.get("/v1/costs/summary", response_model=SummaryOut)
async def get_costs_summary(session: SessionDep) -> SummaryOut:
    now = datetime.now(UTC)
    windows = costs_service.period_bounds(now)

    async def _total(start: datetime, end: datetime) -> float:
        result = await costs_service.query_costs(
            session,
            group_by="provider",
            start=start,
            end=end,
        )
        return result.total_usd

    today_usd = await _total(*windows["today"])
    last_7d_usd = await _total(*windows["last_7d"])
    last_30d_usd = await _total(*windows["last_30d"])
    month_to_date_usd = await _total(*windows["month_to_date"])

    top_agents = (
        await costs_service.query_costs(
            session,
            group_by="agent",
            start=windows["last_30d"][0],
            end=now,
        )
    ).groups[:5]
    top_models = (
        await costs_service.query_costs(
            session,
            group_by="model",
            start=windows["last_30d"][0],
            end=now,
        )
    ).groups[:5]

    budget_rows = await budgets_service.list_budgets(session)
    budget_statuses = [await BudgetOut.from_model(session, row) for row in budget_rows]

    warnings = await costs_service.price_coverage_warnings(
        session,
        since=windows["last_30d"][0],
    )

    return SummaryOut(
        today_usd=today_usd,
        last_7d_usd=last_7d_usd,
        last_30d_usd=last_30d_usd,
        month_to_date_usd=month_to_date_usd,
        top_agents=top_agents,
        top_models=top_models,
        budgets=budget_statuses,
        price_coverage_warnings=warnings,
    )


@router.get("/v1/costs/runs/{run_id}", response_model=costs_service.RunCostOut)
async def get_run_cost(run_id: str, session: SessionDep) -> costs_service.RunCostOut:
    result = await costs_service.query_run_cost(session, run_id)
    if result is None:
        raise ApiError(404, "not_found", f"run {run_id!r} not found")
    return result


__all__ = ["router"]
