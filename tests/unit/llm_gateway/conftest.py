"""Shared fixtures for gateway pipeline unit tests: a fake clock/sleeper so retry/backoff/circuit
breaker timing is deterministic and instant."""

from dataclasses import dataclass, field
from typing import Any

import pytest

from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart


@dataclass
class FakeClock:
    t: float = 0.0

    def now(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


@dataclass
class FakeSleeper:
    clock: FakeClock
    slept: list[float] = field(default_factory=list)

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.clock.advance(seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def sleeper(clock: FakeClock) -> FakeSleeper:
    return FakeSleeper(clock)


def make_request(text: str = "hello", **kwargs: Any) -> GenerateRequest:
    return GenerateRequest(
        model="",
        messages=[Message(role="user", content=[TextPart(text=text)])],
        context=CallContext(tenant_id="ten_test", purpose="test"),
        **kwargs,
    )
