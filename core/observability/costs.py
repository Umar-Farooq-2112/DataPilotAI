"""Cost aggregation (SPEC-014 R1): the SQL a request's `group_by` compiles to, and the three read
models the API serves straight from. Every query is tenant-scoped through `tenant_select`/explicit
`tenant_id` filters, never trusts a caller-supplied tenant id, and stays inside the existing
`cost_entries (tenant_id, created_at)` / `(run_id)` indexes plus the new `(tenant_id, provider,
model, created_at)` composite this spec's migration adds.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import Date, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.tenancy import get_tenant_id
from core.engine.models import Run, Step
from core.llm_gateway.models import CostEntry

GroupBy = Literal["agent", "run", "model", "provider", "day", "purpose"]
MAX_RANGE_DAYS = 366


class InvalidRange(ValueError):
    """Raised when `from`/`to` are out of order or span more than `MAX_RANGE_DAYS`."""


class CostGroup(BaseModel):
    key: str
    label: str
    usd: float
    calls: int
    tokens_in: int
    tokens_out: int
    cached_tokens: int
    avg_latency_ms: float | None
    error_rate: float


class CostsResult(BaseModel):
    total_usd: float
    calls: int
    tokens_in: int
    tokens_out: int
    cached_tokens: int
    groups: list[CostGroup]


def validate_range(start: datetime, end: datetime) -> None:
    if end <= start:
        raise InvalidRange("`to` must be after `from`")
    if (end - start) > timedelta(days=MAX_RANGE_DAYS):
        raise InvalidRange(f"range cannot exceed {MAX_RANGE_DAYS} days")


def _group_key_expr(group_by: GroupBy) -> Any:
    """The column/func expression a request's `group_by` selects and groups by."""
    if group_by == "model":
        return CostEntry.model
    if group_by == "provider":
        return CostEntry.provider
    if group_by == "purpose":
        return CostEntry.purpose
    if group_by == "run":
        return CostEntry.run_id
    if group_by == "agent":
        return Run.agent_id
    if group_by == "day":
        return cast(CostEntry.created_at, Date)
    raise ValueError(f"unknown group_by: {group_by!r}")  # pragma: no cover - Literal guards this


async def query_costs(
    session: AsyncSession,
    *,
    group_by: GroupBy,
    start: datetime,
    end: datetime,
    agent_id: str | None = None,
    run_id: str | None = None,
    mode: str | None = None,
) -> CostsResult:
    validate_range(start, end)
    tenant_id = get_tenant_id()

    needs_run_join = group_by in ("agent",) or agent_id is not None or mode is not None
    key_expr = _group_key_expr(group_by)

    error_count = func.sum(case((CostEntry.status == "error", 1), else_=0))
    stmt = select(
        key_expr.label("key"),
        func.coalesce(func.sum(CostEntry.usd), 0).label("usd"),
        func.count().label("calls"),
        func.coalesce(func.sum(CostEntry.tokens_in), 0).label("tokens_in"),
        func.coalesce(func.sum(CostEntry.tokens_out), 0).label("tokens_out"),
        func.coalesce(func.sum(CostEntry.cached_tokens), 0).label("cached_tokens"),
        func.avg(CostEntry.latency_ms).label("avg_latency_ms"),
        error_count.label("error_count"),
    ).where(
        CostEntry.tenant_id == tenant_id,
        CostEntry.created_at >= start,
        CostEntry.created_at < end,
    )
    if needs_run_join:
        stmt = stmt.join(Run, Run.id == CostEntry.run_id, isouter=True)
    if agent_id is not None:
        stmt = stmt.where(Run.agent_id == agent_id)
    if run_id is not None:
        stmt = stmt.where(CostEntry.run_id == run_id)
    if mode is not None:
        stmt = stmt.where(Run.mode == mode)
    stmt = stmt.group_by(key_expr).order_by(func.sum(CostEntry.usd).desc())

    rows = (await session.execute(stmt)).all()

    groups = [
        CostGroup(
            key=_format_key(group_by, row.key),
            label=_format_key(group_by, row.key),
            usd=float(row.usd),
            calls=int(row.calls),
            tokens_in=int(row.tokens_in),
            tokens_out=int(row.tokens_out),
            cached_tokens=int(row.cached_tokens),
            avg_latency_ms=float(row.avg_latency_ms) if row.avg_latency_ms is not None else None,
            error_rate=(float(row.error_count) / row.calls) if row.calls else 0.0,
        )
        for row in rows
    ]
    if group_by == "day":
        groups = _zero_fill_days(groups, start, end)

    total_usd = sum(g.usd for g in groups)
    total_calls = sum(g.calls for g in groups)
    total_tokens_in = sum(g.tokens_in for g in groups)
    total_tokens_out = sum(g.tokens_out for g in groups)
    total_cached = sum(g.cached_tokens for g in groups)

    return CostsResult(
        total_usd=total_usd,
        calls=total_calls,
        tokens_in=total_tokens_in,
        tokens_out=total_tokens_out,
        cached_tokens=total_cached,
        groups=groups,
    )


def _format_key(group_by: GroupBy, value: object) -> str:
    if value is None:
        return "(none)"
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _zero_fill_days(groups: list[CostGroup], start: datetime, end: datetime) -> list[CostGroup]:
    by_day = {g.key: g for g in groups}
    out: list[CostGroup] = []
    day = start.date()
    last_day = end.date() if end.time() != datetime.min.time() else (end - timedelta(days=1)).date()
    while day <= last_day:
        key = day.isoformat()
        out.append(
            by_day.get(
                key,
                CostGroup(
                    key=key,
                    label=key,
                    usd=0.0,
                    calls=0,
                    tokens_in=0,
                    tokens_out=0,
                    cached_tokens=0,
                    avg_latency_ms=None,
                    error_rate=0.0,
                ),
            )
        )
        day += timedelta(days=1)
    return out


class CallOut(BaseModel):
    step_id: str | None
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    cached_tokens: int
    usd: float
    latency_ms: int | None
    status: str
    created_at: datetime


class StepCostOut(BaseModel):
    step_id: str
    node_type: str | None
    usd: float
    calls: list[CallOut]


class RunCostOut(BaseModel):
    run_id: str
    total_usd: float
    run_cost_usd: float
    steps: list[StepCostOut]


async def query_run_cost(session: AsyncSession, run_id: str) -> RunCostOut | None:
    tenant_id = get_tenant_id()
    run = await session.get(Run, run_id)
    if run is None or run.tenant_id != tenant_id:
        return None

    entries = (
        (
            await session.execute(
                select(CostEntry)
                .where(CostEntry.tenant_id == tenant_id, CostEntry.run_id == run_id)
                .order_by(CostEntry.created_at)
            )
        )
        .scalars()
        .all()
    )
    node_types: dict[str, str | None] = {}
    step_ids = {e.step_id for e in entries if e.step_id is not None}
    if step_ids:
        step_rows = (
            (await session.execute(select(Step).where(Step.id.in_(step_ids)))).scalars().all()
        )
        node_types = {s.id: s.node_type for s in step_rows}

    by_step: dict[str, list[CallOut]] = {}
    for entry in entries:
        key = entry.step_id or "(none)"
        by_step.setdefault(key, []).append(
            CallOut(
                step_id=entry.step_id,
                provider=entry.provider,
                model=entry.model,
                tokens_in=entry.tokens_in,
                tokens_out=entry.tokens_out,
                cached_tokens=entry.cached_tokens,
                usd=float(entry.usd),
                latency_ms=entry.latency_ms,
                status=entry.status,
                created_at=entry.created_at,
            )
        )
    steps = [
        StepCostOut(
            step_id=step_id,
            node_type=node_types.get(step_id),
            usd=sum(c.usd for c in calls),
            calls=calls,
        )
        for step_id, calls in by_step.items()
    ]
    total_usd = sum(s.usd for s in steps)
    return RunCostOut(
        run_id=run_id, total_usd=total_usd, run_cost_usd=float(run.cost_usd), steps=steps
    )


class PriceCoverageWarning(BaseModel):
    provider: str
    model: str


async def price_coverage_warnings(
    session: AsyncSession, *, since: datetime
) -> list[PriceCoverageWarning]:
    """R1's summary warning list: (provider, model) pairs that billed tokens but recorded `$0`,
    the same signature `core.llm_gateway.cost.record_cost_entry` leaves behind when no
    `model_prices` row covers the model."""
    tenant_id = get_tenant_id()
    stmt = (
        select(CostEntry.provider, CostEntry.model)
        .where(
            CostEntry.tenant_id == tenant_id,
            CostEntry.created_at >= since,
            CostEntry.usd == 0,
            (CostEntry.tokens_in > 0) | (CostEntry.tokens_out > 0),
        )
        .group_by(CostEntry.provider, CostEntry.model)
    )
    rows = (await session.execute(stmt)).all()
    return [PriceCoverageWarning(provider=row.provider, model=row.model) for row in rows]


def period_bounds(now: datetime) -> dict[str, tuple[datetime, datetime]]:
    """Today/7d/30d/month-to-date windows, all in UTC, `[start, end)`."""
    now = now.astimezone(UTC)
    today_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
    month_start = datetime(now.year, now.month, 1, tzinfo=UTC)
    return {
        "today": (today_start, now),
        "last_7d": (now - timedelta(days=7), now),
        "last_30d": (now - timedelta(days=30), now),
        "month_to_date": (month_start, now),
    }


__all__ = [
    "GroupBy",
    "MAX_RANGE_DAYS",
    "InvalidRange",
    "CostGroup",
    "CostsResult",
    "validate_range",
    "query_costs",
    "CallOut",
    "StepCostOut",
    "RunCostOut",
    "query_run_cost",
    "PriceCoverageWarning",
    "price_coverage_warnings",
    "period_bounds",
]
