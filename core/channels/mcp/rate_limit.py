"""Per-endpoint rate limiting and concurrency cap for MCP calls (SPEC-013 R8).

shortcut: a fixed-window counter (per minute) plus a one-second burst window, not a true token
bucket - simpler to reason about and test, and close enough for v1's single-token-per-endpoint
rate limits; upgrade to a sliding-window or Redis Lua token bucket if burst smoothing matters.

Concurrency (the "6th concurrent call returns busy" acceptance criterion) uses a plain counter
incremented on entry and decremented on exit, with `too_many_requests` semantics via a TTL as a
safety net against a crashed caller never decrementing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from typing import Protocol

CONCURRENCY_TTL_SECONDS = 30


class SupportsRateLimitRedis(Protocol):
    def incr(self, name: str, /) -> Awaitable[int]: ...
    def expire(self, name: str, seconds: int, /) -> Awaitable[object]: ...
    def decr(self, name: str, /) -> Awaitable[int]: ...
    def ttl(self, name: str, /) -> Awaitable[int]: ...


class RateLimited(Exception):
    """Raised when the per-minute or burst limit is exceeded."""


class ConcurrencyLimitReached(Exception):
    """Raised when the endpoint already has `concurrency_cap` in-flight calls."""


def _minute_key(endpoint_id: str) -> str:
    return f"mcp:rate:{endpoint_id}:minute"


def _burst_key(endpoint_id: str) -> str:
    return f"mcp:rate:{endpoint_id}:burst"


def _concurrency_key(endpoint_id: str) -> str:
    return f"mcp:concurrency:{endpoint_id}"


async def check_rate_limit(
    client: SupportsRateLimitRedis,
    *,
    endpoint_id: str,
    limit_per_min: int,
    burst: int,
) -> None:
    """Raises `RateLimited` if this call would exceed the per-minute or burst limit; otherwise
    records the call. Called once per attempted call, before any work is done."""
    minute_count = await client.incr(_minute_key(endpoint_id))
    if minute_count == 1:
        await client.expire(_minute_key(endpoint_id), 60)
    burst_count = await client.incr(_burst_key(endpoint_id))
    if burst_count == 1:
        await client.expire(_burst_key(endpoint_id), 1)
    if burst_count > burst or minute_count > limit_per_min:
        raise RateLimited(f"rate limit exceeded for endpoint {endpoint_id}")


@asynccontextmanager
async def concurrency_slot(
    client: SupportsRateLimitRedis, *, endpoint_id: str, concurrency_cap: int
) -> AsyncIterator[None]:
    count = await client.incr(_concurrency_key(endpoint_id))
    await client.expire(_concurrency_key(endpoint_id), CONCURRENCY_TTL_SECONDS)
    if count > concurrency_cap:
        await client.decr(_concurrency_key(endpoint_id))
        raise ConcurrencyLimitReached(f"endpoint {endpoint_id} already has {concurrency_cap} calls")
    try:
        yield
    finally:
        await client.decr(_concurrency_key(endpoint_id))


__all__ = [
    "SupportsRateLimitRedis",
    "RateLimited",
    "ConcurrencyLimitReached",
    "check_rate_limit",
    "concurrency_slot",
]
