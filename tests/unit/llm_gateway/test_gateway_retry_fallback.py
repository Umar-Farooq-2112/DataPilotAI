"""The gateway's retry/fallback/circuit-breaker pipeline (R4), acceptance criteria 4-6."""

import pytest

from core.llm_gateway.errors import (
    AuthError,
    ContextLengthExceeded,
    InvalidRequest,
    ProviderError,
    RateLimited,
    Timeout,
    Unavailable,
)
from core.llm_gateway.providers.fake import FakeProvider
from core.llm_gateway.testing import use_fake_gateway
from tests.unit.llm_gateway.conftest import FakeClock, FakeSleeper, make_request


async def test_rate_limited_waits_retries_and_succeeds(
    clock: FakeClock, sleeper: FakeSleeper
) -> None:
    h = use_fake_gateway(clock=clock, sleeper=sleeper)
    h.fake.queue_generate(RateLimited("rl", provider="fake", model="m", retry_after_s=2))
    resp = await h.gateway.generate("small", make_request())
    assert resp.text is not None
    assert sleeper.slept == [2.0]


async def test_rate_limited_falls_back_after_three_failed_retries(
    clock: FakeClock, sleeper: FakeSleeper
) -> None:
    h = use_fake_gateway(clock=clock, sleeper=sleeper)
    other = FakeProvider()
    h.route_source.add_route("small", "other", "other-model")
    h.route_source.add_provider("other", other)
    for _ in range(4):  # initial + 3 retries, all failing
        h.fake.queue_generate(RateLimited("rl", provider="fake", model="m", retry_after_s=1))
    resp = await h.gateway.generate("small", make_request())
    assert resp.provider == "fake"  # the deterministic default, served by `other`
    assert len(other.call_log) == 1
    assert len(sleeper.slept) == 3


async def test_retry_after_is_capped_at_30_seconds(clock: FakeClock, sleeper: FakeSleeper) -> None:
    h = use_fake_gateway(clock=clock, sleeper=sleeper)
    h.fake.queue_generate(RateLimited("rl", provider="fake", model="m", retry_after_s=999))
    await h.gateway.generate("small", make_request())
    assert sleeper.slept == [30.0]


async def test_timeout_retries_once_then_falls_back(clock: FakeClock, sleeper: FakeSleeper) -> None:
    h = use_fake_gateway(clock=clock, sleeper=sleeper)
    other = FakeProvider()
    h.route_source.add_route("small", "other", "other-model")
    h.route_source.add_provider("other", other)
    for _ in range(2):
        h.fake.queue_generate(Timeout("timeout", provider="fake", model="m"))
    await h.gateway.generate("small", make_request())
    assert len(other.call_log) == 1


async def test_unavailable_retries_twice_with_backoff_then_falls_back(
    clock: FakeClock, sleeper: FakeSleeper
) -> None:
    h = use_fake_gateway(clock=clock, sleeper=sleeper)
    other = FakeProvider()
    h.route_source.add_route("small", "other", "other-model")
    h.route_source.add_provider("other", other)
    for _ in range(3):
        h.fake.queue_generate(Unavailable("down", provider="fake", model="m"))
    await h.gateway.generate("small", make_request())
    assert len(other.call_log) == 1
    assert len(sleeper.slept) == 2
    assert sleeper.slept[0] >= 1.0 and sleeper.slept[0] < 1.25
    assert sleeper.slept[1] >= 2.0 and sleeper.slept[1] < 2.25


async def test_auth_error_falls_back(clock: FakeClock, sleeper: FakeSleeper) -> None:
    h = use_fake_gateway(clock=clock, sleeper=sleeper)
    other = FakeProvider()
    h.route_source.add_route("small", "other", "other-model")
    h.route_source.add_provider("other", other)
    h.fake.queue_generate(AuthError("bad key", provider="fake", model="m"))
    await h.gateway.generate("small", make_request())
    assert len(other.call_log) == 1


async def test_invalid_request_does_not_fall_back(clock: FakeClock, sleeper: FakeSleeper) -> None:
    h = use_fake_gateway(clock=clock, sleeper=sleeper)
    other = FakeProvider()
    h.route_source.add_route("small", "other", "other-model")
    h.route_source.add_provider("other", other)
    h.fake.queue_generate(InvalidRequest("bad", provider="fake", model="m"))
    with pytest.raises(InvalidRequest):
        await h.gateway.generate("small", make_request())
    assert len(other.call_log) == 0


async def test_provider_error_retries_once_then_falls_back(
    clock: FakeClock, sleeper: FakeSleeper
) -> None:
    h = use_fake_gateway(clock=clock, sleeper=sleeper)
    other = FakeProvider()
    h.route_source.add_route("small", "other", "other-model")
    h.route_source.add_provider("other", other)
    for _ in range(2):
        h.fake.queue_generate(ProviderError("weird", provider="fake", model="m"))
    await h.gateway.generate("small", make_request())
    assert len(other.call_log) == 1


async def test_circuit_breaker_opens_after_five_consecutive_failures_then_probes(
    clock: FakeClock, sleeper: FakeSleeper
) -> None:
    h = use_fake_gateway(clock=clock, sleeper=sleeper)
    for _ in range(6):  # two exhausted calls: 3 + 3 attempts
        h.fake.queue_generate(Unavailable("down", provider="fake", model="m"))
    for _ in range(2):
        with pytest.raises(Unavailable):
            await h.gateway.generate("small", make_request())
    assert h.gateway._breaker.is_open("fake")

    with pytest.raises(ProviderError):
        await h.gateway.generate("small", make_request())

    clock.advance(60.0)
    from core.llm_gateway.types import GenerateResponse, Usage

    h.fake.queue_generate(
        GenerateResponse(
            text="ok",
            finish_reason="stop",
            usage=Usage(input_tokens=1, output_tokens=1),
            provider="fake",
            model="fake-model",
            latency_ms=0,
        )
    )
    resp = await h.gateway.generate("small", make_request())
    assert resp.text == "ok"
    assert not h.gateway._breaker.is_open("fake")


async def test_context_length_exceeded_is_raised_when_no_candidate_has_room() -> None:
    h = use_fake_gateway()
    h.route_source._candidates["small"][0] = h.route_source._candidates["small"][0].__class__(
        "fake", "fake-model", "generate", {"max_context_tokens": 1}, 0
    )
    with pytest.raises(ContextLengthExceeded):
        await h.gateway.generate("small", make_request("x" * 1000))


async def test_no_routes_configured_raises_provider_error() -> None:
    h = use_fake_gateway(tiers=())
    with pytest.raises(ProviderError):
        await h.gateway.generate("small", make_request())
