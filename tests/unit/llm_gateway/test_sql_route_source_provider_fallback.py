"""`SqlRouteSource.provider()` must degrade to `None` (so the gateway tries the next candidate)
when a candidate provider fails to build - e.g. a missing secret - the same way it already does
for a missing or disabled provider row, instead of letting the exception crash the whole
`gateway.generate()` call. Found live during WS6 item 3's cost/routing eval: the "mid" tier's
first candidate (anthropic, no key provisioned) was taking down calls that should have fallen
back to its working second candidate (azure)."""

from dataclasses import dataclass

import pytest

from core.common.secrets import Secret, SecretNotFound
from core.llm_gateway.models import LlmProvider
from core.llm_gateway.sql_ports import SqlRouteSource


@dataclass
class _FakeClock:
    _t: float = 0.0

    def now(self) -> float:
        return self._t


class _AlwaysRaisesSecrets:
    """Structurally satisfies the `SecretsStore` protocol; `get()` always raises, simulating a
    missing secret."""

    async def get(self, ref: str) -> Secret:
        raise SecretNotFound(ref)

    async def put(self, ref: str, value: str) -> None:
        raise NotImplementedError

    async def delete(self, ref: str) -> None:
        raise NotImplementedError

    async def exists(self, ref: str) -> bool:
        return False


@pytest.mark.asyncio
async def test_provider_returns_none_when_build_fails_on_missing_secret() -> None:
    route_source = SqlRouteSource(
        session_factory=None,  # type: ignore[arg-type]
        secrets=_AlwaysRaisesSecrets(),
        clock=_FakeClock(),
    )
    tenant_id = "ten_test"
    row = LlmProvider(
        id="llm_test",
        tenant_id=tenant_id,
        name="anthropic",
        kind="anthropic",
        config={},
        api_key_ref="secret://llm/anthropic",
        enabled=True,
    )
    # Pre-seed the loaded-state caches so `_ensure_loaded` skips its DB query entirely.
    route_source._routes_loaded_at[tenant_id] = route_source.clock.now()
    route_source._routes[tenant_id] = {}
    route_source._provider_rows[(tenant_id, "anthropic")] = row

    provider = await route_source.provider(tenant_id, "anthropic")

    assert provider is None
