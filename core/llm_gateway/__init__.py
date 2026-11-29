"""The unified LLM interface, providers, routing, cache and cost ledger (SPEC-004).

`get_gateway()` is the dependency-injectable production factory (R9); `use_fake_gateway()`
(re-exported from `core.llm_gateway.testing`) is the test helper every other spec's tests use
instead of real models. The engine wires `get_gateway()`'s result into `ctx.llm` in SPEC-007
without changing this module.
"""

from functools import lru_cache

from core.common.db import get_session_factory
from core.common.redis import get_redis
from core.common.secrets import LocalFileSecretsStore, SecretsStore
from core.common.settings import get_settings
from core.llm_gateway.cache import ResponseCache
from core.llm_gateway.gateway import LLMGateway, RealClock
from core.llm_gateway.sql_ports import SqlCostLedger, SqlRouteSource
from core.llm_gateway.testing import use_fake_gateway

__all__ = ["LLMGateway", "get_gateway", "use_fake_gateway"]


@lru_cache
def get_gateway() -> LLMGateway:
    settings = get_settings()
    secrets: SecretsStore = LocalFileSecretsStore(
        settings.secrets_file, settings.secrets_master_key.get_secret_value()
    )
    clock = RealClock()
    session_factory = get_session_factory()
    return LLMGateway(
        route_source=SqlRouteSource(session_factory=session_factory, secrets=secrets, clock=clock),
        cost_ledger=SqlCostLedger(session_factory=session_factory),
        cache=ResponseCache(get_redis(), settings.llm_cache_ttl_s),
        clock=clock,
        cache_ttl_s=settings.llm_cache_ttl_s,
        run_budget_usd=settings.llm_run_budget_usd,
        budget_enforce=settings.llm_budget_enforce,
    )
