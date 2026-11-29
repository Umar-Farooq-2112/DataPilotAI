"""Fault injection test hook (SPEC-009 R12): named points in the write path that a test can arm,
only when `APP_ENV=test`, to `SIGKILL` the process or raise an exception right at that point.
Used by the chaos/fault-injection tests (`tests/chaos`, `tests/integration`) to exercise crash
reconciliation (R7) deterministically instead of relying on random timing.

Arming is process-local (an in-memory dict): the chaos harness arms a point in the *worker*
process before it reaches the write path, typically via an environment variable the worker reads
at startup (`arm_from_env`), since the harness and the worker are separate processes.
"""

from __future__ import annotations

import os
import signal
from typing import Literal

from core.common.settings import get_settings

FaultPoint = Literal[
    "after_preview", "before_customer_commit", "after_customer_commit", "before_done_marker"
]

_ARMED: dict[str, Literal["kill", "raise"]] = {}

_ENV_VAR = "DATAPILOT_ARMED_FAULT"  # "<point>:<kill|raise>"


class FaultInjected(RuntimeError):
    """Raised at an armed point when the action is `raise` (never `kill`, which exits the
    process directly and so never returns to raise anything)."""


def arm(point: FaultPoint, action: Literal["kill", "raise"] = "raise") -> None:
    if get_settings().app_env != "test":
        raise RuntimeError("fault injection is only available when APP_ENV=test")
    _ARMED[point] = action


def disarm(point: FaultPoint) -> None:
    _ARMED.pop(point, None)


def disarm_all() -> None:
    _ARMED.clear()


def arm_from_env() -> None:
    """Called once at worker startup: reads `DATAPILOT_ARMED_FAULT=<point>:<kill|raise>` so a
    chaos test can arm a fault in a worker it spawns as a separate process."""
    raw = os.environ.get(_ENV_VAR)
    if not raw:
        return
    point, _, action = raw.partition(":")
    arm(point, action or "raise")  # type: ignore[arg-type]


def maybe_trigger(point: FaultPoint) -> None:
    """Called at each of the four points in the write path (R12). A no-op unless `point` is
    armed; fires at most once (the point is disarmed as soon as it fires)."""
    if get_settings().app_env != "test":
        return
    action = _ARMED.get(point)
    if action is None:
        return
    disarm(point)
    if action == "kill":
        # `signal.SIGKILL` only exists on POSIX; this path is only ever armed by the (POSIX-only)
        # chaos harness, never on Windows, so the attribute is looked up dynamically.
        os.kill(os.getpid(), getattr(signal, "SIGKILL"))  # noqa: B009
    raise FaultInjected(f"fault injected at {point!r}")


__all__ = [
    "FaultPoint",
    "FaultInjected",
    "arm",
    "disarm",
    "disarm_all",
    "arm_from_env",
    "maybe_trigger",
]
