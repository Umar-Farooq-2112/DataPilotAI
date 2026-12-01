"""OpenTelemetry metric instruments (SPEC-014 R4): one `Meter` per process, created once at import
time exactly like `core.observability.tracing`'s tracer. `opentelemetry-api` alone gives a no-op
meter when no SDK/exporter is configured (`core.observability.otel_setup` wires the real one), so
recording metrics here is always safe.

Every label below is a *kind*, never an id (tenant/run/step ids live on span attributes, not metric
labels): this keeps cardinality bounded regardless of how many tenants, runs or steps exist. The one
exception the spec itself calls for is `dp_worker_heartbeat_timestamp{worker}`, where "worker" is
the small, slowly-changing set of running worker processes, not a per-event id.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from opentelemetry import metrics

_meter = metrics.get_meter("datapilot")

# ---- engine (R4) --------------------------------------------------------------------------
runs_total = _meter.create_counter("dp_runs_total", description="Runs started, by kind/mode/status")
run_duration_seconds = _meter.create_histogram(
    "dp_run_duration_seconds", unit="s", description="Run wall-clock duration"
)
steps_total = _meter.create_counter(
    "dp_steps_total", description="Steps completed, by node_type/status"
)
step_duration_seconds = _meter.create_histogram(
    "dp_step_duration_seconds", unit="s", description="Step wall-clock duration"
)
engine_overhead_seconds = _meter.create_histogram(
    "dp_engine_overhead_seconds",
    unit="s",
    description="Time from a step becoming ready to a worker claiming and starting it",
)
queue_depth = _meter.create_gauge("dp_queue_depth", description="Unleased step_queue rows")
queue_oldest_ready_age_seconds = _meter.create_gauge(
    "dp_queue_oldest_ready_age_seconds", unit="s", description="Age of the oldest ready step"
)
lease_expired_total = _meter.create_counter(
    "dp_lease_expired_total", description="Leases reaped as expired"
)
retries_total = _meter.create_counter(
    "dp_retries_total", description="Step retries, by error_class"
)
worker_heartbeat_timestamp = _meter.create_gauge(
    "dp_worker_heartbeat_timestamp", unit="s", description="Unix time of a worker's last heartbeat"
)

# ---- llm_gateway (R4) ---------------------------------------------------------------------
llm_calls_total = _meter.create_counter(
    "dp_llm_calls_total", description="LLM calls, by provider/model/status"
)
llm_tokens_total = _meter.create_counter(
    "dp_llm_tokens_total", description="LLM tokens, by provider/model/direction"
)
llm_cost_usd_total = _meter.create_counter(
    "dp_llm_cost_usd_total", unit="usd", description="LLM cost, by provider/model"
)
llm_latency_seconds = _meter.create_histogram(
    "dp_llm_latency_seconds", unit="s", description="LLM call latency, by provider/model"
)
llm_fallbacks_total = _meter.create_counter(
    "dp_llm_fallbacks_total", description="Route fallbacks, by from_provider/to_provider"
)
llm_cache_hits_total = _meter.create_counter(
    "dp_llm_cache_hits_total", description="LLM cache hits"
)

# ---- db_gateway (R4) ----------------------------------------------------------------------
db_queries_total = _meter.create_counter("dp_db_queries_total", description="Queries, by outcome")
db_query_duration_seconds = _meter.create_histogram(
    "dp_db_query_duration_seconds", unit="s", description="Customer-database query duration"
)

# ---- policy (R4) --------------------------------------------------------------------------
policy_decisions_total = _meter.create_counter(
    "dp_policy_decisions_total", description="Policy rule decisions, by rule/result"
)
approvals_pending = _meter.create_gauge(
    "dp_approvals_pending", description="Approvals currently pending"
)

# ---- mcp (R4; instrumented by SPEC-013, which owns apps/mcp's call sites) ------------------
mcp_calls_total = _meter.create_counter(
    "dp_mcp_calls_total", description="MCP tool calls, by tool_kind/status"
)

# ---- http (R4) ----------------------------------------------------------------------------
http_requests_total = _meter.create_counter(
    "dp_http_requests_total", description="HTTP requests, by route/method/status"
)
http_request_duration_seconds = _meter.create_histogram(
    "dp_http_request_duration_seconds", unit="s", description="HTTP request duration, by route"
)

ALL_METRIC_NAMES: tuple[str, ...] = (
    "dp_runs_total",
    "dp_run_duration_seconds",
    "dp_steps_total",
    "dp_step_duration_seconds",
    "dp_engine_overhead_seconds",
    "dp_queue_depth",
    "dp_queue_oldest_ready_age_seconds",
    "dp_lease_expired_total",
    "dp_retries_total",
    "dp_worker_heartbeat_timestamp",
    "dp_llm_calls_total",
    "dp_llm_tokens_total",
    "dp_llm_cost_usd_total",
    "dp_llm_latency_seconds",
    "dp_llm_fallbacks_total",
    "dp_llm_cache_hits_total",
    "dp_db_queries_total",
    "dp_db_query_duration_seconds",
    "dp_policy_decisions_total",
    "dp_approvals_pending",
    "dp_mcp_calls_total",
    "dp_http_requests_total",
    "dp_http_request_duration_seconds",
)

# Labels that would make a metric's cardinality unbounded if ever added (R4's "a test asserts no
# label name is an id"); kept as an explicit denylist so the cardinality test has something to
# check label dicts against without a live collector.
_ID_LABEL_SUFFIXES = ("_id", "id")
_ALLOWED_ID_LIKE_LABELS = frozenset({"worker"})  # R4's one documented exception


def assert_labels_not_ids(labels: Iterable[str]) -> None:
    for label in labels:
        if label in _ALLOWED_ID_LIKE_LABELS:
            continue
        if label.endswith(_ID_LABEL_SUFFIXES):
            raise ValueError(f"metric label {label!r} looks like an id; ids belong on spans only")


@contextmanager
def timer() -> Iterator[list[float]]:
    """Yields a single-element list; on exit it holds the elapsed seconds. Lets call sites do
    `with timer() as t: ...` then read `t[0]` after the block for a histogram observation."""
    start = time.monotonic()
    box: list[float] = [0.0]
    try:
        yield box
    finally:
        box[0] = time.monotonic() - start


__all__ = [
    "runs_total",
    "run_duration_seconds",
    "steps_total",
    "step_duration_seconds",
    "engine_overhead_seconds",
    "queue_depth",
    "queue_oldest_ready_age_seconds",
    "lease_expired_total",
    "retries_total",
    "worker_heartbeat_timestamp",
    "llm_calls_total",
    "llm_tokens_total",
    "llm_cost_usd_total",
    "llm_latency_seconds",
    "llm_fallbacks_total",
    "llm_cache_hits_total",
    "db_queries_total",
    "db_query_duration_seconds",
    "policy_decisions_total",
    "approvals_pending",
    "mcp_calls_total",
    "http_requests_total",
    "http_request_duration_seconds",
    "ALL_METRIC_NAMES",
    "assert_labels_not_ids",
    "timer",
]
