"""Budgets (SPEC-014 R2): CRUD for the API, and the evaluator the scheduler leader runs every 5
minutes. Budgets are advisory only in v1 (no hard stop, per the spec); exceeding one only creates a
notification and an audit row, once per period per threshold.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.common.audit import record_audit
from core.common.ids import new_id
from core.common.tenancy import get_tenant_id, tenant_context, tenant_select
from core.engine.models import Run
from core.llm_gateway.models import CostEntry
from core.notifications.models import Notification as NotificationRow
from core.observability.logging import get_logger
from core.observability.models import Budget

logger = get_logger(__name__)

BudgetScope = Literal["tenant", "agent"]
BudgetPeriod = Literal["day", "month"]


class BudgetNotFound(LookupError):
    pass


class BudgetIn(BaseModel):
    scope: BudgetScope
    agent_id: str | None = None
    period: BudgetPeriod
    limit_usd: float
    warn_pct: int = 80
    enabled: bool = True


class BudgetOut(BaseModel):
    id: str
    scope: BudgetScope
    agent_id: str | None
    period: BudgetPeriod
    limit_usd: float
    warn_pct: int
    enabled: bool
    spend_usd: float = 0.0

    @classmethod
    def from_model(cls, row: Budget, *, spend_usd: float = 0.0) -> BudgetOut:
        return cls(
            id=row.id,
            scope=row.scope,  # type: ignore[arg-type]
            agent_id=row.agent_id,
            period=row.period,  # type: ignore[arg-type]
            limit_usd=float(row.limit_usd),
            warn_pct=row.warn_pct,
            enabled=row.enabled,
            spend_usd=spend_usd,
        )


async def list_budgets(session: AsyncSession) -> list[Budget]:
    result = await session.execute(tenant_select(Budget).order_by(Budget.created_at))
    return list(result.scalars().all())


async def upsert_budget(session: AsyncSession, data: BudgetIn, *, actor: str) -> Budget:
    tenant_id = get_tenant_id()
    existing = (
        (
            await session.execute(
                tenant_select(Budget).where(
                    Budget.scope == data.scope,
                    Budget.agent_id == data.agent_id,
                    Budget.period == data.period,
                )
            )
        )
        .scalars()
        .first()
    )
    if existing is not None:
        existing.limit_usd = data.limit_usd
        existing.warn_pct = data.warn_pct
        existing.enabled = data.enabled
        row = existing
        action = "budget.update"
    else:
        row = Budget(
            id=new_id("bud"),
            tenant_id=tenant_id,
            scope=data.scope,
            agent_id=data.agent_id,
            period=data.period,
            limit_usd=data.limit_usd,
            warn_pct=data.warn_pct,
            enabled=data.enabled,
        )
        session.add(row)
        action = "budget.create"
    await session.flush()
    await record_audit(
        session,
        actor=actor,
        action=action,
        subject_type="budget",
        subject_id=row.id,
        details={
            "scope": row.scope,
            "agent_id": row.agent_id,
            "period": row.period,
            "limit_usd": float(row.limit_usd),
            "enabled": row.enabled,
        },
    )
    return row


async def delete_budget(session: AsyncSession, budget_id: str, *, actor: str) -> None:
    result = await session.execute(tenant_select(Budget).where(Budget.id == budget_id))
    row = result.scalars().first()
    if row is None:
        raise BudgetNotFound(budget_id)
    await session.delete(row)
    await record_audit(
        session,
        actor=actor,
        action="budget.delete",
        subject_type="budget",
        subject_id=budget_id,
        details={"scope": row.scope, "agent_id": row.agent_id, "period": row.period},
    )


def period_start(period: BudgetPeriod, *, now: datetime) -> datetime:
    now = now.astimezone(UTC)
    if period == "day":
        return datetime(now.year, now.month, now.day, tzinfo=UTC)
    return datetime(now.year, now.month, 1, tzinfo=UTC)


def period_key(period: BudgetPeriod, *, now: datetime) -> str:
    start = period_start(period, now=now)
    return start.date().isoformat() if period == "day" else f"{start.year:04d}-{start.month:02d}"


async def period_spend(session: AsyncSession, budget: Budget, *, now: datetime) -> float:
    tenant_id = get_tenant_id()
    start = period_start(budget.period, now=now)  # type: ignore[arg-type]
    stmt = select(func.coalesce(func.sum(CostEntry.usd), 0)).where(
        CostEntry.tenant_id == tenant_id, CostEntry.created_at >= start, CostEntry.created_at <= now
    )
    if budget.scope == "agent":
        stmt = stmt.join(Run, Run.id == CostEntry.run_id).where(Run.agent_id == budget.agent_id)
    return float((await session.execute(stmt)).scalar_one())


async def _insert_notification_once(
    session: AsyncSession,
    *,
    tenant_id: str,
    kind: str,
    title: str,
    body: str,
    payload: dict[str, Any],
    idem_key: str,
) -> bool:
    """`ON CONFLICT (idem_key) DO NOTHING`, returning whether this call is the one that actually
    inserted the row (R2/AC5's "exactly once each" -- a repeat tick within the same period must
    never re-notify or re-audit)."""
    stmt = (
        pg_insert(NotificationRow)
        .values(
            id=new_id("ntf"),
            tenant_id=tenant_id,
            run_id=None,
            channel_type="in_app",
            kind=kind,
            title=title,
            body=body,
            payload=payload,
            status="unread",
            idem_key=idem_key,
        )
        .on_conflict_do_nothing(index_elements=["idem_key"])
        .returning(NotificationRow.id)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none() is not None


class Clock(Protocol):
    def now(self) -> datetime: ...


@dataclass
class RealClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


async def evaluate_budgets(
    session_factory: async_sessionmaker[AsyncSession], *, clock: Clock | None = None
) -> int:
    """SPEC-014 R2/AC5: for each enabled budget, compares period spend to its limit and, once per
    period per threshold, sends a `budget_warning` (at `warn_pct`) or `budget_exceeded` (at 100%)
    notification plus a `budget.*` audit row. Returns how many notifications were (newly) created
    this tick -- idempotent inserts make repeated ticks within the same period a no-op."""
    clock = clock or RealClock()
    now = clock.now()
    created = 0
    async with session_factory() as session:
        budgets = (
            (await session.execute(select(Budget).where(Budget.enabled.is_(True)))).scalars().all()
        )
        for budget in budgets:
            with tenant_context(budget.tenant_id):
                spend = await period_spend(session, budget, now=now)
                limit = float(budget.limit_usd)
                if limit <= 0:
                    continue
                pct = (spend / limit) * 100
                key = period_key(budget.period, now=now)  # type: ignore[arg-type]
                thresholds: list[tuple[str, str]] = []
                if pct >= 100:
                    thresholds.append(("budget_exceeded", "100"))
                elif pct >= budget.warn_pct:
                    thresholds.append(("budget_warning", str(budget.warn_pct)))
                for kind, threshold in thresholds:
                    idem_key = f"{kind}:{budget.id}:{key}"
                    is_new = await _insert_notification_once(
                        session,
                        tenant_id=budget.tenant_id,
                        kind=kind,
                        title=f"Budget {'exceeded' if kind == 'budget_exceeded' else 'warning'}",
                        body=(
                            f"{'Agent ' + budget.agent_id if budget.agent_id else 'Tenant'} "
                            f"{budget.period} budget is at {pct:.0f}% (${spend:.2f} of "
                            f"${limit:.2f})"
                        ),
                        payload={
                            "budget_id": budget.id,
                            "scope": budget.scope,
                            "agent_id": budget.agent_id,
                            "period": budget.period,
                            "spend_usd": spend,
                            "limit_usd": limit,
                            "pct": pct,
                            "threshold": threshold,
                        },
                        idem_key=idem_key,
                    )
                    if is_new:
                        await record_audit(
                            session,
                            actor="system:scheduler",
                            action=kind,
                            subject_type="budget",
                            subject_id=budget.id,
                            details={"spend_usd": spend, "limit_usd": limit, "pct": pct},
                        )
                        created += 1
        await session.commit()
    return created


__all__ = [
    "BudgetNotFound",
    "BudgetIn",
    "BudgetOut",
    "list_budgets",
    "upsert_budget",
    "delete_budget",
    "period_start",
    "period_key",
    "period_spend",
    "Clock",
    "RealClock",
    "evaluate_budgets",
]
