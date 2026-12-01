"""In-process events (SPEC-010 R8/R9): subscribers run, a raising subscriber never propagates to
the publisher, and other subscribers for the same event still run."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from core.common import events


@pytest.fixture(autouse=True)
def _clear() -> Iterator[None]:
    events.clear_subscribers()
    yield
    events.clear_subscribers()


async def test_subscriber_receives_the_published_payload() -> None:
    received: list[dict[str, Any]] = []

    async def handler(event: events.Event) -> None:
        received.append(event.payload)

    events.subscribe("approval.created", handler)
    await events.publish("approval.created", {"approval_id": "apr_1"})
    assert received == [{"approval_id": "apr_1"}]


async def test_a_raising_subscriber_never_reaches_the_publisher() -> None:
    async def bad_handler(event: events.Event) -> None:
        raise RuntimeError("boom")

    events.subscribe("run.failed", bad_handler)
    # must not raise:
    await events.publish("run.failed", {"run_id": "run_1"})


async def test_other_subscribers_still_run_after_one_raises() -> None:
    order: list[str] = []

    async def bad_handler(event: events.Event) -> None:
        order.append("bad")
        raise RuntimeError("boom")

    async def good_handler(event: events.Event) -> None:
        order.append("good")

    events.subscribe("run.failed", bad_handler)
    events.subscribe("run.failed", good_handler)
    await events.publish("run.failed", {"run_id": "run_1"})
    assert order == ["bad", "good"]


async def test_publish_with_no_subscribers_is_a_no_op() -> None:
    await events.publish("nothing.subscribed", {})
