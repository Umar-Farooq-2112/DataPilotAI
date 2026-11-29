"""`use_fake_gateway()` (R9): an `LLMGateway` wired entirely to the `fake` provider and in-memory
doubles for routes, the cost ledger and the cache — no database, no Redis. The engine (SPEC-007)
and almost every later spec's tests build their gateway this way.
"""

from dataclasses import dataclass, field
from typing import Any

from core.llm_gateway.gateway import Clock, LLMGateway, RealClock, RealSleeper, Sleeper
from core.llm_gateway.ports import RouteCandidate
from core.llm_gateway.provider import ModelProvider
from core.llm_gateway.providers.fake import FakeProvider
from core.llm_gateway.types import GenerateResponse

DEFAULT_TIERS: tuple[str, ...] = ("small", "mid", "top", "decide")


@dataclass
class StaticRouteSource:
    """A `RouteSource` test double: fixed candidates and already-built provider instances."""

    _candidates: dict[str, list[RouteCandidate]] = field(default_factory=dict)
    _providers: dict[str, ModelProvider] = field(default_factory=dict)
    _kinds: dict[str, str] = field(default_factory=dict)
    invalidate_calls: list[str | None] = field(default_factory=list)

    async def candidates(self, tenant_id: str, tier: str) -> list[RouteCandidate]:
        return self._candidates.get(tier, [])

    async def provider(self, tenant_id: str, provider_name: str) -> ModelProvider | None:
        return self._providers.get(provider_name)

    async def provider_kind(self, tenant_id: str, provider_name: str) -> str | None:
        return self._kinds.get(provider_name)

    def invalidate(self, tenant_id: str | None = None) -> None:
        self.invalidate_calls.append(tenant_id)

    def add_route(
        self,
        tier: str,
        provider_name: str,
        model: str,
        *,
        mode: str = "generate",
        capabilities_override: dict[str, object] | None = None,
    ) -> None:
        bucket = self._candidates.setdefault(tier, [])
        bucket.append(
            RouteCandidate(provider_name, model, mode, capabilities_override, len(bucket))
        )

    def add_provider(self, name: str, provider: ModelProvider, *, kind: str = "fake") -> None:
        self._providers[name] = provider
        self._kinds[name] = kind


@dataclass
class InMemoryCostLedger:
    """A `CostLedger` test double. `prices[(provider_kind, model)] = (input, output, cached)` per
    million tokens lets a test exercise real cost math without a database."""

    entries: list[dict[str, Any]] = field(default_factory=list)
    prices: dict[tuple[str, str], tuple[float, float, float]] = field(default_factory=dict)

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
        if usd_override is not None:
            usd = usd_override
        else:
            price = self.prices.get((provider_kind, model))
            if price is None:
                usd = 0.0
            else:
                input_rate, output_rate, cached_rate = price
                billable_input = max(tokens_in - cached_tokens, 0)
                usd = (
                    (billable_input / 1_000_000) * input_rate
                    + (cached_tokens / 1_000_000) * cached_rate
                    + (tokens_out / 1_000_000) * output_rate
                )
        self.entries.append(
            {
                "tenant_id": tenant_id,
                "provider_kind": provider_kind,
                "provider_name": provider_name,
                "model": model,
                "purpose": purpose,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "cached_tokens": cached_tokens,
                "latency_ms": latency_ms,
                "status": status,
                "error_class": error_class,
                "run_id": run_id,
                "step_id": step_id,
                "usd": usd,
            }
        )
        return usd

    async def run_spend_so_far(self, run_id: str) -> float:
        return sum(float(e["usd"]) for e in self.entries if e.get("run_id") == run_id)

    async def estimate_cost_usd(
        self, *, provider_kind: str, model: str, estimated_tokens: int
    ) -> float:
        price = self.prices.get((provider_kind, model))
        if price is None:
            return 0.0
        return (estimated_tokens / 1_000_000) * price[0]


@dataclass
class InMemoryCache:
    """A `CacheBackend` test double: a plain dict, no Redis, no TTL."""

    _store: dict[str, GenerateResponse] = field(default_factory=dict)

    async def get(self, key: str) -> GenerateResponse | None:
        return self._store.get(key)

    async def set(self, key: str, response: GenerateResponse) -> None:
        self._store[key] = response


@dataclass
class FakeGatewayHandle:
    gateway: LLMGateway
    fake: FakeProvider
    route_source: StaticRouteSource
    cost_ledger: InMemoryCostLedger
    cache: InMemoryCache


def use_fake_gateway(
    *,
    tiers: tuple[str, ...] = DEFAULT_TIERS,
    clock: Clock | None = None,
    sleeper: Sleeper | None = None,
    run_budget_usd: float | None = None,
    budget_enforce: bool = False,
) -> FakeGatewayHandle:
    """The `fake` provider is routed for every tier (docs/llm/interface.md). Returns a handle
    exposing the gateway plus every test double, so a test can queue responses on `.fake` and
    assert on `.cost_ledger.entries` or `.route_source.invalidate_calls` directly."""
    fake = FakeProvider()
    route_source = StaticRouteSource()
    for tier in tiers:
        route_source.add_route(
            tier, "fake", "fake-model", mode="decide" if tier == "decide" else "generate"
        )
    route_source.add_provider("fake", fake, kind="fake")
    gateway = LLMGateway(
        route_source=route_source,
        cost_ledger=InMemoryCostLedger(),
        cache=InMemoryCache(),
        clock=clock or RealClock(),
        sleeper=sleeper or RealSleeper(),
        run_budget_usd=run_budget_usd,
        budget_enforce=budget_enforce,
    )
    cost_ledger = gateway.cost_ledger
    cache = gateway.cache
    assert isinstance(cost_ledger, InMemoryCostLedger)
    assert isinstance(cache, InMemoryCache)
    return FakeGatewayHandle(
        gateway=gateway, fake=fake, route_source=route_source, cost_ledger=cost_ledger, cache=cache
    )
