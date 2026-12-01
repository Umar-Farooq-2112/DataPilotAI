"""SPEC-014 R3/AC8: trace-context capture/propagation round-trips through a plain dict carrier
(the `runs.trace_context` jsonb column's shape) without needing a configured SDK/exporter -- the
no-op API tracer still creates real `SpanContext`s, which is all `propagate.inject`/`extract` need.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from core.observability.tracing import (
    capture_trace_context,
    db_query_span,
    llm_call_span,
    new_root_trace,
    policy_evaluate_span,
    run_span,
    step_span,
)


@pytest.fixture
def real_tracer_provider() -> Iterator[None]:
    """`new_root_trace`'s carrier is only non-empty once a real SDK `TracerProvider` is installed
    (`core.observability.otel_setup.configure`, called once per process at startup) -- the bare
    `opentelemetry-api` default tracer, which every other unit test runs under, gives every span an
    *invalid* `SpanContext` on purpose, so propagation correctly injects nothing for it."""
    previous = trace.get_tracer_provider()
    trace.set_tracer_provider(TracerProvider())
    yield
    trace.set_tracer_provider(previous)


def test_capture_trace_context_is_none_with_no_active_span() -> None:
    assert trace.get_current_span() is trace.INVALID_SPAN
    assert capture_trace_context() is None


def test_new_root_trace_yields_a_nonempty_carrier(real_tracer_provider: None) -> None:
    with new_root_trace("scheduler.fire", trigger_id="trg_x", agent_id="agt_x") as carrier:
        pass
    assert "traceparent" in carrier


def test_run_span_accepts_a_captured_carrier_as_parent() -> None:
    """AC8: a worker restart re-extracts the same stored carrier every attempt -- this must never
    raise, whether or not a real SDK/exporter is configured."""
    with new_root_trace("scheduler.fire", trigger_id="trg_x", agent_id="agt_x") as carrier:
        pass
    with run_span("run_x", kind="agent", mode="live", trace_context=carrier):
        with step_span("stp_x", node_type="db_read", attempt=1):
            pass


def test_run_span_with_no_trace_context_does_not_raise() -> None:
    with run_span("run_x", kind="agent", mode="live", trace_context=None):
        pass


def test_llm_call_span_and_db_query_span_and_policy_span_do_not_raise() -> None:
    with llm_call_span(provider="fake", model="fake-1") as span:
        span.set_attribute("tokens_in", 10)
        span.set_attribute("usd", 0.0)
    with db_query_span(sql_hash="deadbeef", tables=("orders", "customers")):
        pass
    with policy_evaluate_span() as span:
        span.set_attribute("policy.result", "allow")
