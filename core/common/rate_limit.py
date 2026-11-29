"""Redis-backed login rate limiter, keyed by email and IP (SPEC-003 R3).

The window is fixed (not sliding): the first failure in a 15-minute window starts the window, and
`LOGIN_MAX_ATTEMPTS` failures within it block further attempts until it expires. A successful login
clears the counter immediately. `email` is lowercased before hashing so the limit cannot be dodged
by case alone.
"""

import hashlib
from collections.abc import Awaitable
from typing import Any, Protocol

WINDOW_SECONDS = 15 * 60


class SupportsRateLimitRedis(Protocol):
    """The subset of `redis.asyncio.Redis` that the rate limiter needs (see the positional-only
    and `Awaitable`-return notes on `core.common.sessions.SupportsSessionRedis`)."""

    def get(self, name: str, /) -> Awaitable[str | bytes | None]: ...
    def incr(self, name: str, /) -> Awaitable[int]: ...
    def expire(self, name: str, seconds: int, /) -> Awaitable[Any]: ...
    def ttl(self, name: str, /) -> Awaitable[int]: ...
    def delete(self, name: str, /) -> Awaitable[Any]: ...


def _key(email: str, ip: str) -> str:
    digest = hashlib.sha256(f"{email.strip().lower()}:{ip}".encode()).hexdigest()
    return f"loginattempts:{digest}"


async def blocked_retry_after(
    client: SupportsRateLimitRedis, *, email: str, ip: str, max_attempts: int
) -> int | None:
    """Returns seconds until the limit clears if already at or over `max_attempts`, else None."""
    raw = await client.get(_key(email, ip))
    count = int(raw) if raw is not None else 0
    if count < max_attempts:
        return None
    ttl = await client.ttl(_key(email, ip))
    return ttl if ttl > 0 else WINDOW_SECONDS


async def record_failure(client: SupportsRateLimitRedis, *, email: str, ip: str) -> None:
    key = _key(email, ip)
    count = await client.incr(key)
    if count == 1:
        await client.expire(key, WINDOW_SECONDS)


async def clear(client: SupportsRateLimitRedis, *, email: str, ip: str) -> None:
    await client.delete(_key(email, ip))
