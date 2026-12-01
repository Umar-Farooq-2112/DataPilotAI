"""Per-endpoint rate limiting and concurrency cap (SPEC-013 R8), against a fake in-memory Redis."""

from __future__ import annotations

import pytest

from core.channels.mcp.rate_limit import (
    ConcurrencyLimitReached,
    RateLimited,
    check_rate_limit,
    concurrency_slot,
)


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, int] = {}

    async def incr(self, name: str) -> int:
        self.values[name] = self.values.get(name, 0) + 1
        return self.values[name]

    async def decr(self, name: str) -> int:
        self.values[name] = self.values.get(name, 0) - 1
        return self.values[name]

    async def expire(self, name: str, seconds: int) -> None:
        return None

    async def ttl(self, name: str) -> int:
        return -1


async def test_under_the_limit_is_allowed() -> None:
    redis = FakeRedis()
    for _ in range(5):
        await check_rate_limit(redis, endpoint_id="ep_1", limit_per_min=60, burst=20)


async def test_over_the_per_minute_limit_raises_rate_limited() -> None:
    redis = FakeRedis()
    for _ in range(3):
        await check_rate_limit(redis, endpoint_id="ep_1", limit_per_min=3, burst=20)
    with pytest.raises(RateLimited):
        await check_rate_limit(redis, endpoint_id="ep_1", limit_per_min=3, burst=20)


async def test_over_the_burst_limit_raises_rate_limited() -> None:
    redis = FakeRedis()
    for _ in range(2):
        await check_rate_limit(redis, endpoint_id="ep_1", limit_per_min=1_000, burst=2)
    with pytest.raises(RateLimited):
        await check_rate_limit(redis, endpoint_id="ep_1", limit_per_min=1_000, burst=2)


async def test_separate_endpoints_do_not_share_a_bucket() -> None:
    redis = FakeRedis()
    for _ in range(3):
        await check_rate_limit(redis, endpoint_id="ep_1", limit_per_min=3, burst=20)
    await check_rate_limit(redis, endpoint_id="ep_2", limit_per_min=3, burst=20)


async def test_concurrency_slot_releases_on_success() -> None:
    redis = FakeRedis()
    async with concurrency_slot(redis, endpoint_id="ep_1", concurrency_cap=1):
        assert redis.values["mcp:concurrency:ep_1"] == 1
    assert redis.values["mcp:concurrency:ep_1"] == 0


async def test_concurrency_slot_releases_on_exception() -> None:
    redis = FakeRedis()
    with pytest.raises(ValueError):
        async with concurrency_slot(redis, endpoint_id="ep_1", concurrency_cap=1):
            raise ValueError("boom")
    assert redis.values["mcp:concurrency:ep_1"] == 0


async def test_sixth_concurrent_call_is_rejected() -> None:
    redis = FakeRedis()
    slots = [concurrency_slot(redis, endpoint_id="ep_1", concurrency_cap=5) for _ in range(6)]
    for slot in slots[:5]:
        await slot.__aenter__()
    with pytest.raises(ConcurrencyLimitReached):
        await slots[5].__aenter__()
    for slot in slots[:5]:
        await slot.__aexit__(None, None, None)
