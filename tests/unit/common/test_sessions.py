"""Unit tests for the session store's expiry math, using a fake in-memory Redis with a
monkeypatched clock (per the SPEC-003 test plan) rather than a real Redis instance."""

from collections.abc import Callable

import pytest

from core.common import sessions


class FakeRedis:
    def __init__(self) -> None:
        self._data: dict[str, str] = {}
        self.expire_calls: list[tuple[str, int]] = []
        self.deleted: list[str] = []

    async def get(self, name: str) -> str | None:
        return self._data.get(name)

    async def set(self, name: str, value: str, ex: int | None = None) -> bool:
        self._data[name] = value
        return True

    async def expire(self, name: str, seconds: int) -> bool:
        self.expire_calls.append((name, seconds))
        return True

    async def delete(self, name: str) -> int:
        self.deleted.append(name)
        return 1 if self._data.pop(name, None) is not None else 0


def _fake_clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    def set_now(value: float) -> None:
        monkeypatch.setattr(sessions.time, "time", lambda: value)

    return set_now


async def test_create_and_get_roundtrip(monkeypatch: pytest.MonkeyPatch) -> None:
    set_now = _fake_clock(monkeypatch)
    set_now(1_000_000.0)
    client = FakeRedis()

    session_id, csrf = await sessions.create_session(
        client,
        user_id="usr_1",
        tenant_id="ten_1",
        email="a@example.com",
        role="admin",
        ttl_hours=12,
    )
    data = await sessions.get_session(client, session_id, ttl_hours=12)

    assert data is not None
    assert data.user_id == "usr_1"
    assert data.tenant_id == "ten_1"
    assert data.email == "a@example.com"
    assert data.role == "admin"
    assert data.csrf == csrf


async def test_session_ids_and_csrf_tokens_are_unique(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_clock(monkeypatch)(1_000_000.0)
    client = FakeRedis()
    id_a, csrf_a = await sessions.create_session(
        client, user_id="u", tenant_id="t", email="e", role="admin", ttl_hours=12
    )
    id_b, csrf_b = await sessions.create_session(
        client, user_id="u", tenant_id="t", email="e", role="admin", ttl_hours=12
    )
    assert id_a != id_b
    assert csrf_a != csrf_b


async def test_get_session_refreshes_sliding_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    set_now = _fake_clock(monkeypatch)
    set_now(1_000_000.0)
    client = FakeRedis()
    session_id, _ = await sessions.create_session(
        client, user_id="u", tenant_id="t", email="e", role="admin", ttl_hours=1
    )

    set_now(1_000_100.0)  # 100 seconds later, well within the 1-hour sliding TTL
    await sessions.get_session(client, session_id, ttl_hours=1)

    assert client.expire_calls[-1] == (sessions._redis_key(session_id), 3600)


async def test_absolute_cap_limits_ttl_even_with_a_long_sliding_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_now = _fake_clock(monkeypatch)
    set_now(0.0)
    client = FakeRedis()
    session_id, _ = await sessions.create_session(
        client, user_id="u", tenant_id="t", email="e", role="admin", ttl_hours=48
    )

    six_days_later = 6 * 24 * 3600
    set_now(float(six_days_later))
    data = await sessions.get_session(client, session_id, ttl_hours=48)

    assert data is not None
    remaining_absolute = sessions.ABSOLUTE_MAX_SECONDS - six_days_later
    refreshed_ttl = client.expire_calls[-1][1]
    assert refreshed_ttl <= remaining_absolute
    assert refreshed_ttl < 48 * 3600


async def test_session_expires_at_the_absolute_maximum(monkeypatch: pytest.MonkeyPatch) -> None:
    set_now = _fake_clock(monkeypatch)
    set_now(0.0)
    client = FakeRedis()
    session_id, _ = await sessions.create_session(
        client, user_id="u", tenant_id="t", email="e", role="admin", ttl_hours=1
    )

    eight_days_later = 8 * 24 * 3600
    set_now(float(eight_days_later))
    data = await sessions.get_session(client, session_id, ttl_hours=1)

    assert data is None
    assert sessions._redis_key(session_id) in client.deleted


async def test_delete_session_removes_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_clock(monkeypatch)(1_000_000.0)
    client = FakeRedis()
    session_id, _ = await sessions.create_session(
        client, user_id="u", tenant_id="t", email="e", role="admin", ttl_hours=12
    )

    await sessions.delete_session(client, session_id)

    assert await sessions.get_session(client, session_id, ttl_hours=12) is None


async def test_get_session_returns_none_for_unknown_id(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_clock(monkeypatch)(1_000_000.0)
    client = FakeRedis()
    assert await sessions.get_session(client, "no-such-session", ttl_hours=12) is None
