"""Per-provider, in-process circuit breaker (R4): 5 consecutive `Unavailable`/`Timeout` errors
open it for 60 s, then one probe request decides. State is per process in v1 (documented in
docs/llm/interface.md); nothing here is shared across worker processes or restarts.
"""

from dataclasses import dataclass, field
from typing import Protocol

OPEN_AFTER_CONSECUTIVE_FAILURES = 5
OPEN_DURATION_S = 60.0
# Accumulated float sleeps (e.g. several injected retry backoffs in a fake-clock test) can land a
# whisker under OPEN_DURATION_S due to floating-point error; this tolerance keeps "the open window
# has elapsed" from being a hair-trigger-sensitive equality check.
_EPSILON_S = 1e-6


class Clock(Protocol):
    def now(self) -> float: ...


@dataclass
class _BreakerState:
    consecutive_failures: int = 0
    opened_at: float | None = None
    probe_in_flight: bool = False


@dataclass
class CircuitBreaker:
    """One instance per gateway; tracks every provider name it has seen."""

    _clock: Clock
    _states: dict[str, _BreakerState] = field(default_factory=dict)

    def _state(self, provider: str) -> _BreakerState:
        return self._states.setdefault(provider, _BreakerState())

    def allow(self, provider: str) -> bool:
        """True if a call may be attempted now (closed, or open long enough for one probe)."""
        state = self._state(provider)
        if state.opened_at is None:
            return True
        if self._clock.now() - state.opened_at >= OPEN_DURATION_S - _EPSILON_S:
            if state.probe_in_flight:
                return False  # one probe at a time
            state.probe_in_flight = True
            return True
        return False

    def record_success(self, provider: str) -> None:
        state = self._state(provider)
        state.consecutive_failures = 0
        state.opened_at = None
        state.probe_in_flight = False

    def record_failure(self, provider: str, *, countable: bool) -> None:
        """`countable` is True only for Unavailable/Timeout (R4); other errors don't trip it."""
        state = self._state(provider)
        if state.opened_at is not None:
            # A failed probe re-opens the breaker for another full window.
            state.opened_at = self._clock.now()
            state.probe_in_flight = False
            return
        if not countable:
            return
        state.consecutive_failures += 1
        if state.consecutive_failures >= OPEN_AFTER_CONSECUTIVE_FAILURES:
            state.opened_at = self._clock.now()

    def is_open(self, provider: str) -> bool:
        state = self._state(provider)
        if state.opened_at is None:
            return False
        return self._clock.now() - state.opened_at < OPEN_DURATION_S - _EPSILON_S
