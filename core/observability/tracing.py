"""OTel spans for runs and steps (R17). Exporter wiring (where spans actually go) is SPEC-014's
job; `opentelemetry-api` alone (already a dependency) gives a no-op tracer when no SDK/exporter is
configured, so creating spans here is safe and inert until SPEC-014 configures one.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace

_tracer = trace.get_tracer("datapilot.engine")


@contextmanager
def run_span(run_id: str, *, kind: str, mode: str) -> Iterator[None]:
    with _tracer.start_as_current_span(
        "engine.run", attributes={"run_id": run_id, "kind": kind, "mode": mode}
    ):
        yield


@contextmanager
def step_span(step_id: str, *, node_type: str, attempt: int) -> Iterator[None]:
    with _tracer.start_as_current_span(
        "engine.step", attributes={"step_id": step_id, "node_type": node_type, "attempt": attempt}
    ):
        yield


def set_span_error(exc: BaseException, **attributes: Any) -> None:
    span = trace.get_current_span()
    span.record_exception(exc)
    for key, value in attributes.items():
        span.set_attribute(key, value)


__all__ = ["run_span", "step_span", "set_span_error"]
