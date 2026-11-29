"""The gateway's three swappable dependencies (R9): a route/provider source, a cost ledger and a
response cache. Production wires these to Postgres/Redis (`core/llm_gateway/sql_ports.py`);
`use_fake_gateway()` (`core/llm_gateway/testing.py`) wires them to in-memory doubles so almost
every other spec's tests can use the gateway with no database and no Redis at all.
"""

from dataclasses import dataclass
from typing import Protocol

from core.llm_gateway.provider import ModelProvider
from core.llm_gateway.types import GenerateResponse


@dataclass
class RouteCandidate:
    """One ordered entry of a `model_routes` tier: a concrete class (not a `Protocol`), shared by
    `SqlRouteSource` and `StaticRouteSource`, so `list[RouteCandidate]` means the same type on both
    sides of the `RouteSource` boundary (a `Protocol` here would hit `list`'s invariance under
    `mypy --strict`: a structurally-matching-but-distinct element type does not satisfy it)."""

    provider_name: str
    model: str
    mode: str
    capabilities_override: dict[str, object] | None
    position: int


class RouteSource(Protocol):
    async def candidates(self, tenant_id: str, tier: str) -> list[RouteCandidate]: ...

    async def provider(self, tenant_id: str, provider_name: str) -> ModelProvider | None: ...

    async def provider_kind(self, tenant_id: str, provider_name: str) -> str | None: ...

    def invalidate(self, tenant_id: str | None = None) -> None:
        """Called immediately after a route or provider update through the API (R2)."""
        ...


class CostLedger(Protocol):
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
    ) -> float: ...

    async def run_spend_so_far(self, run_id: str) -> float: ...

    async def estimate_cost_usd(
        self, *, provider_kind: str, model: str, estimated_tokens: int
    ) -> float: ...


class CacheBackend(Protocol):
    async def get(self, key: str) -> GenerateResponse | None: ...

    async def set(self, key: str, response: GenerateResponse) -> None: ...
