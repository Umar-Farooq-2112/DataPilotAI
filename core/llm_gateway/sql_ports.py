"""Production implementations of `core.llm_gateway.ports` (R2, R5): routes/providers from
Postgres (refreshed every 30 s and on demand), the cost ledger written via `core.llm_gateway.cost`.
"""

from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.common.secrets import SecretsStore
from core.llm_gateway.budget import estimate_cost_usd as _estimate_cost_usd
from core.llm_gateway.budget import run_spend_so_far as _run_spend_so_far
from core.llm_gateway.cost import record_cost_entry
from core.llm_gateway.models import LlmProvider, ModelRoute
from core.llm_gateway.ports import RouteCandidate
from core.llm_gateway.provider import ModelProvider
from core.llm_gateway.registry import build_provider
from core.observability.logging import get_logger

ROUTE_REFRESH_INTERVAL_S = 30.0

logger = get_logger(__name__)


class Clock(Protocol):
    def now(self) -> float: ...


@dataclass
class SqlRouteSource:
    session_factory: async_sessionmaker[AsyncSession]
    secrets: SecretsStore
    clock: Clock

    _routes: dict[str, dict[str, list[RouteCandidate]]] = field(default_factory=dict)
    _routes_loaded_at: dict[str, float] = field(default_factory=dict)
    _provider_rows: dict[tuple[str, str], LlmProvider] = field(default_factory=dict)
    _providers: dict[tuple[str, str], ModelProvider] = field(default_factory=dict)

    def invalidate(self, tenant_id: str | None = None) -> None:
        if tenant_id is None:
            self._routes.clear()
            self._routes_loaded_at.clear()
            self._provider_rows.clear()
            self._providers.clear()
            return
        self._routes.pop(tenant_id, None)
        self._routes_loaded_at.pop(tenant_id, None)
        for key in [k for k in self._provider_rows if k[0] == tenant_id]:
            self._provider_rows.pop(key, None)
            self._providers.pop(key, None)

    async def _ensure_loaded(self, tenant_id: str) -> None:
        loaded_at = self._routes_loaded_at.get(tenant_id)
        if loaded_at is not None and self.clock.now() - loaded_at < ROUTE_REFRESH_INTERVAL_S:
            return
        async with self.session_factory() as session:
            route_rows = (
                (
                    await session.execute(
                        select(ModelRoute)
                        .where(ModelRoute.tenant_id == tenant_id)
                        .order_by(ModelRoute.tier, ModelRoute.position)
                    )
                )
                .scalars()
                .all()
            )
            provider_rows = (
                (
                    await session.execute(
                        select(LlmProvider).where(LlmProvider.tenant_id == tenant_id)
                    )
                )
                .scalars()
                .all()
            )
        by_tier: dict[str, list[RouteCandidate]] = {}
        for row in route_rows:
            by_tier.setdefault(row.tier, []).append(
                RouteCandidate(
                    row.provider_name, row.model, row.mode, row.capabilities_override, row.position
                )
            )
        self._routes[tenant_id] = by_tier
        self._routes_loaded_at[tenant_id] = self.clock.now()
        for provider_row in provider_rows:
            self._provider_rows[(tenant_id, provider_row.name)] = provider_row

    async def candidates(self, tenant_id: str, tier: str) -> list[RouteCandidate]:
        await self._ensure_loaded(tenant_id)
        return self._routes.get(tenant_id, {}).get(tier, [])

    async def provider(self, tenant_id: str, provider_name: str) -> ModelProvider | None:
        await self._ensure_loaded(tenant_id)
        key = (tenant_id, provider_name)
        if key in self._providers:
            return self._providers[key]
        row = self._provider_rows.get(key)
        if row is None or not row.enabled:
            return None
        try:
            provider = await build_provider(row, self.secrets)
        except Exception:
            # A candidate that can't be built (missing secret, bad config) must degrade to "try
            # the next candidate" like a disabled/missing row does above, not crash the whole
            # tier - found live during WS6's item 3 eval, where the "mid" tier's first candidate
            # (anthropic, no key provisioned) was taking down calls that should have fallen back
            # to its working second candidate (azure).
            logger.warning(f"llm_provider_build_failed provider_name={provider_name!r}")
            return None
        self._providers[key] = provider
        return provider

    async def provider_kind(self, tenant_id: str, provider_name: str) -> str | None:
        await self._ensure_loaded(tenant_id)
        row = self._provider_rows.get((tenant_id, provider_name))
        return row.kind if row else None


@dataclass
class SqlCostLedger:
    session_factory: async_sessionmaker[AsyncSession]

    async def record(
        self,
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
        return await record_cost_entry(
            self.session_factory,
            tenant_id=tenant_id,
            provider_kind=provider_kind,
            provider_name=provider_name,
            model=model,
            purpose=purpose,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cached_tokens=cached_tokens,
            latency_ms=latency_ms,
            status=status,
            error_class=error_class,
            run_id=run_id,
            step_id=step_id,
            usd_override=usd_override,
        )

    async def run_spend_so_far(self, run_id: str) -> float:
        return await _run_spend_so_far(self.session_factory, run_id=run_id)

    async def estimate_cost_usd(
        self, *, provider_kind: str, model: str, estimated_tokens: int
    ) -> float:
        return await _estimate_cost_usd(
            self.session_factory,
            provider_kind=provider_kind,
            model=model,
            estimated_tokens=estimated_tokens,
        )
