"""Unit tests for the login rate limiter, using a fake in-memory Redis."""

from core.common import rate_limit


class FakeRedis:
    def __init__(self) -> None:
        self._data: dict[str, int] = {}
        self._ttl: dict[str, int] = {}
        self.deleted: list[str] = []

    async def get(self, name: str) -> str | None:
        value = self._data.get(name)
        return None if value is None else str(value)

    async def incr(self, name: str) -> int:
        self._data[name] = self._data.get(name, 0) + 1
        return self._data[name]

    async def expire(self, name: str, seconds: int) -> bool:
        self._ttl[name] = seconds
        return True

    async def ttl(self, name: str) -> int:
        return self._ttl.get(name, -1)

    async def delete(self, name: str) -> int:
        self.deleted.append(name)
        self._ttl.pop(name, None)
        return 1 if self._data.pop(name, None) is not None else 0


async def test_not_blocked_with_no_prior_attempts() -> None:
    client = FakeRedis()
    result = await rate_limit.blocked_retry_after(
        client, email="a@x.com", ip="1.2.3.4", max_attempts=5
    )
    assert result is None


async def test_blocked_after_reaching_max_attempts() -> None:
    client = FakeRedis()
    for _ in range(5):
        await rate_limit.record_failure(client, email="a@x.com", ip="1.2.3.4")

    result = await rate_limit.blocked_retry_after(
        client, email="a@x.com", ip="1.2.3.4", max_attempts=5
    )
    assert result is not None
    assert result > 0


async def test_not_blocked_one_attempt_under_the_limit() -> None:
    client = FakeRedis()
    for _ in range(4):
        await rate_limit.record_failure(client, email="a@x.com", ip="1.2.3.4")

    result = await rate_limit.blocked_retry_after(
        client, email="a@x.com", ip="1.2.3.4", max_attempts=5
    )
    assert result is None


async def test_first_failure_sets_the_window_expiry() -> None:
    client = FakeRedis()
    await rate_limit.record_failure(client, email="a@x.com", ip="1.2.3.4")
    key = rate_limit._key("a@x.com", "1.2.3.4")
    assert client._ttl[key] == rate_limit.WINDOW_SECONDS


async def test_clear_removes_the_counter() -> None:
    client = FakeRedis()
    await rate_limit.record_failure(client, email="a@x.com", ip="1.2.3.4")
    await rate_limit.clear(client, email="a@x.com", ip="1.2.3.4")

    result = await rate_limit.blocked_retry_after(
        client, email="a@x.com", ip="1.2.3.4", max_attempts=1
    )
    assert result is None


async def test_email_case_and_whitespace_do_not_evade_the_limit() -> None:
    client = FakeRedis()
    await rate_limit.record_failure(client, email=" A@X.com ", ip="1.2.3.4")
    await rate_limit.record_failure(client, email="a@x.com", ip="1.2.3.4")

    result = await rate_limit.blocked_retry_after(
        client, email="a@x.com", ip="1.2.3.4", max_attempts=2
    )
    assert result is not None


async def test_different_ip_is_a_separate_bucket() -> None:
    client = FakeRedis()
    for _ in range(5):
        await rate_limit.record_failure(client, email="a@x.com", ip="1.2.3.4")

    result = await rate_limit.blocked_retry_after(
        client, email="a@x.com", ip="9.9.9.9", max_attempts=5
    )
    assert result is None
