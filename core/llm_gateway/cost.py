"""The cost ledger (R5): prices a provider attempt and writes one `cost_entries` row in its own
short transaction, never the caller's (so a ledger write survives a rolled-back caller).
"""

import time
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.common.ids import new_id
from core.llm_gateway.models import CostEntry, ModelPrice
from core.observability import metrics
from core.observability.logging import get_logger

logger = get_logger(__name__)

_MISSING_PRICE_LOG_INTERVAL_S = 3600.0
_last_missing_price_log: dict[str, float] = {}


async def latest_price(
    session_factory: async_sessionmaker[AsyncSession], *, provider_kind: str, model: str
) -> ModelPrice | None:
    async with session_factory() as session:
        stmt = (
            select(ModelPrice)
            .where(
                ModelPrice.provider_kind == provider_kind,
                ModelPrice.model == model,
                ModelPrice.effective_from <= datetime.now(UTC),
            )
            .order_by(ModelPrice.effective_from.desc())
            .limit(1)
        )
        result: ModelPrice | None = (await session.execute(stmt)).scalars().first()
        return result


def compute_usd(
    price: ModelPrice, *, input_tokens: int, output_tokens: int, cached_input_tokens: int
) -> float:
    billable_input = max(input_tokens - cached_input_tokens, 0)
    usd = (billable_input / 1_000_000) * float(price.input_per_mtok)
    usd += (cached_input_tokens / 1_000_000) * float(price.cached_input_per_mtok)
    usd += (output_tokens / 1_000_000) * float(price.output_per_mtok)
    return usd


def _log_missing_price_once(provider_kind: str, model: str) -> None:
    key = f"{provider_kind}:{model}"
    now = time.time()
    last = _last_missing_price_log.get(key)
    if last is not None and now - last < _MISSING_PRICE_LOG_INTERVAL_S:
        return
    _last_missing_price_log[key] = now
    logger.warning(f"missing_price provider_kind={provider_kind} model={model}")


async def record_cost_entry(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    provider_kind: str,
    provider_name: str,
    model: str,
    purpose: str,
    tokens_in: int,
    tokens_out: int,
    cached_tokens: int,
    latency_ms: int | None,
    status: str,
    error_class: str | None,
    run_id: str | None,
    step_id: str | None,
    usd_override: float | None = None,
) -> float:
    """Writes one row and returns the `usd` it recorded. `usd_override` is used for cache hits
    (always `0.0`, R4) so no price lookup is needed."""
    if usd_override is not None:
        usd = usd_override
    else:
        price = await latest_price(session_factory, provider_kind=provider_kind, model=model)
        if price is None:
            usd = 0.0
            _log_missing_price_once(provider_kind, model)
        else:
            usd = compute_usd(
                price,
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                cached_input_tokens=cached_tokens,
            )
    async with session_factory() as session:
        session.add(
            CostEntry(
                id=new_id("cost"),
                tenant_id=tenant_id,
                run_id=run_id,
                step_id=step_id,
                purpose=purpose,
                provider=provider_name,
                model=model,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cached_tokens=cached_tokens,
                usd=usd,
                latency_ms=latency_ms,
                status=status,
                error_class=error_class,
            )
        )
        await session.commit()

    # SPEC-014 R4: one choke point for every LLM call (including cache hits, via `usd_override`),
    # so this is where every `dp_llm_*` metric is recorded, labeled by provider/model only (never
    # by tenant/run/step -- those stay on span attributes).
    labels = {"provider": provider_name, "model": model}
    metrics.llm_calls_total.add(1, {**labels, "status": status})
    metrics.llm_tokens_total.add(tokens_in, {**labels, "direction": "in"})
    metrics.llm_tokens_total.add(tokens_out, {**labels, "direction": "out"})
    metrics.llm_cost_usd_total.add(usd, labels)
    if latency_ms is not None:
        metrics.llm_latency_seconds.record(latency_ms / 1000, labels)
    if purpose.endswith(".cache_hit"):
        metrics.llm_cache_hits_total.add(1)
    return usd
