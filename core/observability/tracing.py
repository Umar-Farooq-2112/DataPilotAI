"""OTel spans for runs and steps (R17). Exporter wiring (where spans actually go) is SPEC-014's
job; `opentelemetry-api` alone (already a dependency) gives a no-op tracer when no SDK/exporter is
configured, so creating spans here is safe and inert until SPEC-014 configures one.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import propagate, trace
from opentelemetry.trace import Span

_tracer = trace.get_tracer("datapilot.engine")

# AttributeValue (R3): "no raw SQL text, no prompts, no secrets" -- every span helper below only
# ever takes the specific, pre-scrubbed attribute names R3 lists (tenant_id, run_id, step_id,
# agent_id, node_type, sql_hash, tables, provider, model, tokens_in, tokens_out, usd,
# policy.result), never a free-form payload.


def capture_trace_context() -> dict[str, str] | None:
    """R3: injects the *currently active* span's W3C `traceparent` into a plain carrier dict, for
    storing on `runs.trace_context`. `None` (not `{}`) when there is no active span to capture
    (e.g. a background job with tracing fully disabled), so callers can tell "nothing to store"
    apart from "stored an empty carrier"."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier or None


@contextmanager
def new_root_trace(name: str, **attributes: Any) -> Iterator[dict[str, str]]:
    """R3/AC8: starts a fresh root span (for a scheduler-fired run, which has no incoming HTTP
    request to inherit a trace from) and yields its carrier, to store on `runs.trace_context`."""
    with _tracer.start_as_current_span(name, attributes=attributes):
        yield capture_trace_context() or {}


@contextmanager
def http_span(route: str, *, method: str, tenant_id: str | None) -> Iterator[Span]:
    attributes: dict[str, Any] = {"http.route": route, "http.method": method}
    if tenant_id is not None:
        attributes["tenant_id"] = tenant_id
    with _tracer.start_as_current_span("http.request", attributes=attributes) as span:
        yield span


def _extract(trace_context: dict[str, str] | None) -> Any:
    return propagate.extract(trace_context) if trace_context else None


@contextmanager
def run_span(
    run_id: str, *, kind: str, mode: str, trace_context: dict[str, str] | None = None
) -> Iterator[None]:
    with _tracer.start_as_current_span(
        "run",
        context=_extract(trace_context),
        attributes={"run_id": run_id, "kind": kind, "mode": mode},
    ):
        yield


@contextmanager
def step_span(step_id: str, *, node_type: str, attempt: int) -> Iterator[None]:
    with _tracer.start_as_current_span(
        "step", attributes={"step_id": step_id, "node_type": node_type, "attempt": attempt}
    ):
        yield


@contextmanager
def llm_call_span(*, provider: str, model: str) -> Iterator[Span]:
    with _tracer.start_as_current_span(
        "llm.call", attributes={"provider": provider, "model": model}
    ) as span:
        yield span


@contextmanager
def db_query_span(*, sql_hash: str, tables: tuple[str, ...]) -> Iterator[Span]:
    with _tracer.start_as_current_span(
        "db.query", attributes={"sql_hash": sql_hash, "tables": list(tables)}
    ) as span:
        yield span


@contextmanager
def policy_evaluate_span() -> Iterator[Span]:
    with _tracer.start_as_current_span("policy.evaluate") as span:
        yield span


@contextmanager
def approval_wait_span(approval_id: str) -> Iterator[Span]:
    with _tracer.start_as_current_span(
        "approval.wait", attributes={"approval_id": approval_id}
    ) as span:
        yield span


def set_span_error(exc: BaseException, **attributes: Any) -> None:
    span = trace.get_current_span()
    span.record_exception(exc)
    for key, value in attributes.items():
        span.set_attribute(key, value)


__all__ = [
    "capture_trace_context",
    "new_root_trace",
    "http_span",
    "run_span",
    "step_span",
    "llm_call_span",
    "db_query_span",
    "policy_evaluate_span",
    "approval_wait_span",
    "set_span_error",
]
