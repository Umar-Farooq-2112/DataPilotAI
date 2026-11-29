"""Per-provider circuit breaker (R4): opens after 5 consecutive countable failures for 60s, then
allows exactly one probe."""

from core.llm_gateway.circuit_breaker import CircuitBreaker
from tests.unit.llm_gateway.conftest import FakeClock


def test_stays_closed_under_the_threshold(clock: FakeClock) -> None:
    breaker = CircuitBreaker(clock)
    for _ in range(4):
        breaker.record_failure("p", countable=True)
    assert not breaker.is_open("p")
    assert breaker.allow("p")


def test_opens_on_the_fifth_consecutive_countable_failure(clock: FakeClock) -> None:
    breaker = CircuitBreaker(clock)
    for _ in range(5):
        breaker.record_failure("p", countable=True)
    assert breaker.is_open("p")
    assert not breaker.allow("p")


def test_non_countable_failures_never_open_it(clock: FakeClock) -> None:
    breaker = CircuitBreaker(clock)
    for _ in range(10):
        breaker.record_failure("p", countable=False)
    assert not breaker.is_open("p")


def test_a_success_resets_the_counter(clock: FakeClock) -> None:
    breaker = CircuitBreaker(clock)
    for _ in range(4):
        breaker.record_failure("p", countable=True)
    breaker.record_success("p")
    for _ in range(4):
        breaker.record_failure("p", countable=True)
    assert not breaker.is_open("p")


def test_one_probe_allowed_after_the_open_window_then_closed_on_success(clock: FakeClock) -> None:
    breaker = CircuitBreaker(clock)
    for _ in range(5):
        breaker.record_failure("p", countable=True)
    assert not breaker.allow("p")
    clock.advance(60.0)
    assert breaker.allow("p")  # the one probe
    assert not breaker.allow("p")  # a second concurrent probe is not allowed
    breaker.record_success("p")
    assert not breaker.is_open("p")
    assert breaker.allow("p")


def test_a_failed_probe_reopens_for_another_full_window(clock: FakeClock) -> None:
    breaker = CircuitBreaker(clock)
    for _ in range(5):
        breaker.record_failure("p", countable=True)
    clock.advance(60.0)
    assert breaker.allow("p")
    breaker.record_failure("p", countable=True)
    assert breaker.is_open("p")
    clock.advance(59.0)
    assert not breaker.allow("p")
    clock.advance(1.0)
    assert breaker.allow("p")


def test_providers_are_tracked_independently(clock: FakeClock) -> None:
    breaker = CircuitBreaker(clock)
    for _ in range(5):
        breaker.record_failure("a", countable=True)
    assert breaker.is_open("a")
    assert not breaker.is_open("b")
