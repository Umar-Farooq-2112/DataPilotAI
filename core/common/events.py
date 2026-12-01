"""In-process system events (R8): async publish/subscribe, one process-wide registry.

A publisher (`core.policy.approvals` on `approval.created`, `core.engine.materialize` on
`run.failed`) calls `publish(event_type, payload)`; every subscriber registered for that type runs
in turn. A subscriber that raises is logged and never propagates to the publisher (R9) — one
broken subscriber must never affect approvals or run completion, the actual business operations
the event merely reports on.

No other `core` module is imported here (`core.common` imports nothing else, R6 of
`docs/architecture/overview.md`); failures are logged via the stdlib `logging` module directly
rather than `core.observability.logging`.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("datapilot.events")


@dataclass(frozen=True)
class Event:
    type: str
    payload: dict[str, Any]


EventHandler = Callable[[Event], Awaitable[None]]

_subscribers: dict[str, list[EventHandler]] = defaultdict(list)


def subscribe(event_type: str, handler: EventHandler) -> None:
    _subscribers[event_type].append(handler)


def clear_subscribers(event_type: str | None = None) -> None:
    """Test-only: resets the registry so tests don't leak subscribers into each other."""
    if event_type is None:
        _subscribers.clear()
    else:
        _subscribers.pop(event_type, None)


async def publish(event_type: str, payload: dict[str, Any]) -> None:
    event = Event(type=event_type, payload=payload)
    for handler in list(_subscribers.get(event_type, ())):
        try:
            await handler(event)
        except Exception:  # noqa: BLE001 - R9: a subscriber's error never reaches the publisher
            logger.exception("event subscriber failed for %s", event_type)


__all__ = ["Event", "EventHandler", "subscribe", "clear_subscribers", "publish"]
