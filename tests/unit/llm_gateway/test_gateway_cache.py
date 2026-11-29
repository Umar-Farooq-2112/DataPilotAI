"""The cache pipeline (R4), acceptance criterion 8, plus the cache-key helper directly."""

from core.llm_gateway.cache import cache_key
from core.llm_gateway.testing import use_fake_gateway
from tests.unit.llm_gateway.conftest import make_request


async def test_cacheable_second_call_skips_the_provider_and_records_zero_cost() -> None:
    h = use_fake_gateway()
    req = make_request("cache me")
    r1 = await h.gateway.generate("small", req, cacheable=True)
    r2 = await h.gateway.generate("small", req, cacheable=True)
    assert r1.text == r2.text
    assert len(h.fake.call_log) == 1
    assert len(h.cost_ledger.entries) == 2
    assert h.cost_ledger.entries[1]["usd"] == 0.0
    assert h.cost_ledger.entries[1]["purpose"].endswith(".cache_hit")


async def test_non_cacheable_calls_are_never_cached() -> None:
    h = use_fake_gateway()
    req = make_request("not cached")
    await h.gateway.generate("small", req, cacheable=False)
    await h.gateway.generate("small", req, cacheable=False)
    assert len(h.fake.call_log) == 2


def test_cache_key_differs_by_tenant() -> None:
    req = make_request("same text")
    key_a = cache_key(tenant_id="ten_a", provider="openai", model="m", req=req)
    key_b = cache_key(tenant_id="ten_b", provider="openai", model="m", req=req)
    assert key_a != key_b


def test_cache_key_differs_by_provider_and_model() -> None:
    req = make_request("same text")
    base = cache_key(tenant_id="t", provider="openai", model="m1", req=req)
    other_provider = cache_key(tenant_id="t", provider="anthropic", model="m1", req=req)
    other_model = cache_key(tenant_id="t", provider="openai", model="m2", req=req)
    assert base != other_provider
    assert base != other_model


def test_cache_key_ignores_context() -> None:
    req_a = make_request("same")
    req_b = req_a.model_copy(
        update={"context": req_a.context.model_copy(update={"run_id": "run_other"})}
    )
    assert cache_key(tenant_id="t", provider="p", model="m", req=req_a) == cache_key(
        tenant_id="t", provider="p", model="m", req=req_b
    )


def test_cache_key_is_deterministic() -> None:
    req = make_request("same")
    assert cache_key(tenant_id="t", provider="p", model="m", req=req) == cache_key(
        tenant_id="t", provider="p", model="m", req=req
    )
