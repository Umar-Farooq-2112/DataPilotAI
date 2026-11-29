"""`core/llm_gateway/reconcile.py` (R5): sums ledger usage by provider and model for a time range,
for the reconciliation test that compares ledger totals to provider usage.
"""

from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.llm_gateway.models import CostEntry


class ProviderModelTotals(BaseModel):
    provider: str
    model: str
    calls: int
    tokens_in: int
    tokens_out: int
    cached_tokens: int
    usd: float


async def reconcile(
    session: AsyncSession, *, tenant_id: str, start: datetime, end: datetime
) -> list[ProviderModelTotals]:
    stmt = (
        select(
            CostEntry.provider,
            CostEntry.model,
            func.count().label("calls"),
            func.coalesce(func.sum(CostEntry.tokens_in), 0).label("tokens_in"),
            func.coalesce(func.sum(CostEntry.tokens_out), 0).label("tokens_out"),
            func.coalesce(func.sum(CostEntry.cached_tokens), 0).label("cached_tokens"),
            func.coalesce(func.sum(CostEntry.usd), 0).label("usd"),
        )
        .where(
            CostEntry.tenant_id == tenant_id,
            CostEntry.created_at >= start,
            CostEntry.created_at < end,
        )
        .group_by(CostEntry.provider, CostEntry.model)
        .order_by(CostEntry.provider, CostEntry.model)
    )
    rows = (await session.execute(stmt)).all()
    return [
        ProviderModelTotals(
            provider=row.provider,
            model=row.model,
            calls=row.calls,
            tokens_in=int(row.tokens_in),
            tokens_out=int(row.tokens_out),
            cached_tokens=int(row.cached_tokens),
            usd=float(row.usd),
        )
        for row in rows
    ]
