"""Server-side sessions in Redis (SPEC-003 R2).

Redis holds `session:<sha256(session_id)>` -> a small JSON payload (never the raw session id, so a
Redis dump or `KEYS` scan cannot be replayed as a cookie). The sliding TTL is refreshed on every
read, capped so the session never lives longer than `ABSOLUTE_MAX_SECONDS` since creation.

Callers pass the Redis client in (rather than importing `core.common.redis.get_redis()` here) so
unit tests can use a small in-memory fake with a controllable clock, per the SPEC-003 test plan.
"""

import hashlib
import json
import secrets
import time
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any, Protocol

SESSION_KEY_PREFIX = "session:"
ABSOLUTE_MAX_SECONDS = 7 * 24 * 3600
SESSION_ID_BYTES = 32


class SupportsSessionRedis(Protocol):
    """The subset of `redis.asyncio.Redis` that session storage needs.

    Parameters are positional-only (`/`) so this structurally matches `redis.asyncio.Redis`
    (whose real parameter names, e.g. `expire`'s `time`, differ from the ones used here) as well as
    the small in-memory fakes the unit tests use. Methods are declared to return `Awaitable[Any]`
    rather than written as `async def ... -> object`: an `async def` always type-checks as
    returning `Coroutine[Any, Any, R]`, a strict *subtype* of `Awaitable[R]`, so the real client's
    `Awaitable[bool]`/variadic-`delete` methods (supertypes of `Coroutine`) would otherwise fail
    `mypy --strict`, even though none of these return values are ever used here.
    """

    def get(self, name: str, /) -> Awaitable[str | bytes | None]: ...
    def set(self, name: str, value: str, /, *, ex: int | None = None) -> Awaitable[Any]: ...
    def expire(self, name: str, seconds: int, /) -> Awaitable[Any]: ...
    def delete(self, name: str, /) -> Awaitable[Any]: ...


@dataclass(frozen=True)
class SessionData:
    user_id: str
    tenant_id: str
    email: str
    role: str
    csrf: str
    created_at: float


def _redis_key(session_id: str) -> str:
    return SESSION_KEY_PREFIX + hashlib.sha256(session_id.encode()).hexdigest()


def _sliding_seconds(ttl_hours: float) -> int:
    return max(int(ttl_hours * 3600), 1)


def new_session_id() -> str:
    return secrets.token_urlsafe(SESSION_ID_BYTES)


def new_csrf_token() -> str:
    return secrets.token_urlsafe(SESSION_ID_BYTES)


async def create_session(
    client: SupportsSessionRedis,
    *,
    user_id: str,
    tenant_id: str,
    email: str,
    role: str,
    ttl_hours: float,
) -> tuple[str, str]:
    """Creates a new session and returns (session_id, csrf_token)."""
    session_id = new_session_id()
    csrf = new_csrf_token()
    data = SessionData(
        user_id=user_id,
        tenant_id=tenant_id,
        email=email,
        role=role,
        csrf=csrf,
        created_at=time.time(),
    )
    await client.set(_redis_key(session_id), _encode(data), ex=_sliding_seconds(ttl_hours))
    return session_id, csrf


async def get_session(
    client: SupportsSessionRedis, session_id: str, *, ttl_hours: float
) -> SessionData | None:
    """Returns the session if it exists and has not passed its absolute lifetime, refreshing its
    sliding TTL (capped at the absolute maximum) as a side effect. Returns None otherwise."""
    raw = await client.get(_redis_key(session_id))
    if raw is None:
        return None
    data = _decode(raw)
    remaining_absolute = ABSOLUTE_MAX_SECONDS - (time.time() - data.created_at)
    if remaining_absolute <= 0:
        await client.delete(_redis_key(session_id))
        return None
    new_ttl = min(_sliding_seconds(ttl_hours), int(remaining_absolute))
    await client.expire(_redis_key(session_id), max(new_ttl, 1))
    return data


async def delete_session(client: SupportsSessionRedis, session_id: str) -> None:
    await client.delete(_redis_key(session_id))


def _encode(data: SessionData) -> str:
    return json.dumps(
        {
            "user_id": data.user_id,
            "tenant_id": data.tenant_id,
            "email": data.email,
            "role": data.role,
            "csrf": data.csrf,
            "created_at": data.created_at,
        }
    )


def _decode(raw: str | bytes) -> SessionData:
    text = raw.decode() if isinstance(raw, bytes) else raw
    obj = json.loads(text)
    return SessionData(
        user_id=obj["user_id"],
        tenant_id=obj["tenant_id"],
        email=obj["email"],
        role=obj["role"],
        csrf=obj["csrf"],
        created_at=obj["created_at"],
    )
