"""SPEC-014 R4/AC9: every metric the spec names exists, and the label-cardinality guard rejects an
id-shaped label name (catching a regression before it ever reaches a synthetic-load test)."""

import pytest

from core.observability.metrics import ALL_METRIC_NAMES, assert_labels_not_ids

REQUIRED_METRIC_NAMES = {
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
}


def test_every_r4_metric_name_is_declared() -> None:
    assert REQUIRED_METRIC_NAMES <= set(ALL_METRIC_NAMES)


def test_labels_rejects_an_id_shaped_label() -> None:
    with pytest.raises(ValueError, match="run_id"):
        assert_labels_not_ids(["run_id", "status"])


def test_labels_rejects_bare_id_label() -> None:
    with pytest.raises(ValueError, match="id"):
        assert_labels_not_ids(["id"])


def test_labels_accepts_kind_labels() -> None:
    assert_labels_not_ids(["provider", "model", "status", "node_type", "outcome", "result"])


def test_worker_label_is_the_one_documented_exception() -> None:
    assert_labels_not_ids(["worker"])
