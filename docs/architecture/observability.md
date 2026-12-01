---
status: implemented
owner: core/observability
last_reviewed: 2026-12-01
purpose: SPEC-014's spans, metrics catalog, dashboards, alerts, the observability stack's versions and the log-agent decision.
---
# Observability

Every process (`api`, `worker`, `mcp`) carries the same three signals: traces (OpenTelemetry
spans), metrics (OpenTelemetry metrics -> an OTLP collector -> Prometheus) and logs (structured
JSON on stdout, `core/observability/logging.py`). All three are correlated by `trace_id`/`span_id`.

## Exporter configuration (R6)
Settings (`core/common/settings.py`), read by `core/observability/otel_setup.py`'s `configure()`,
called once per process at startup (`apps/api/main.py`, `apps/worker/main.py`, `apps/mcp/main.py`
-- never from `apps.api.app:create_app()` itself, which `tools/docs_check/_openapi.py` calls with
no environment configured at all):

| Setting | Default | Meaning |
| --- | --- | --- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty | OTLP/HTTP collector endpoint. Empty disables export entirely (AC12): spans and metrics are still created (so no code anywhere needs to branch on whether export is on), simply dropped, and nothing is attempted over the network. |
| `OTEL_SERVICE_NAME` | `datapilot-api` | Per process: `datapilot-api`, `datapilot-worker`, `datapilot-mcp` (set in `deploy/docker-compose.yml`'s `env_file`/environment per service). |
| `OTEL_SAMPLING_RATIO` | `1.0` | `TraceIdRatioBased` sampler ratio; `0.2` in `prod` per the spec, `1.0` in `local`/`test`. |
| `METRICS_ENABLED` | `true` | When `false`, the meter provider is still created (no-op export) even with an endpoint configured. |
| `GRAFANA_URL` | unset | Surfaced by `GET /v1/system/status` for a "open in Grafana" link; not required for anything else to work. |

## Traces (R3)
`core/observability/tracing.py` wraps `opentelemetry.trace`: every helper is a context manager
that is always safe to call (a no-op without a configured SDK). The span tree for one run:

```
http.request -> run -> step (attribute node_type) -> db.query / llm.call (attempt spans)
                                                    -> policy.evaluate
                                                    -> approval.wait
```

| Span | Created in | Key attributes |
| --- | --- | --- |
| `http.request` | `apps/api/middleware.py`'s `TracingMiddleware` | `http.route`, `http.method`, `tenant_id` |
| `run` | `core/engine/runner.py`'s `execute_claimed_step` | `run_id`, `kind`, `mode` |
| `step` | same | `step_id`, `node_type`, `attempt` |
| `db.query` | `core/engine/dbcontext.py`'s `run_select` (reads) | `sql_hash`, `tables` -- never raw SQL text |
| `llm.call` | `core/llm_gateway/gateway.py`'s `_execute_with_retries` (one span per attempt) | `provider`, `model`, `tokens_in`, `tokens_out`, `usd` -- never prompt/response text |
| `policy.evaluate` | `core/policy/rules.py`'s `evaluate_all` | `policy.result` (the strictest decision across every rule) |
| `approval.wait` | `core/observability/tracing.py`'s `approval_wait_span` (available for a future caller; approvals are currently resolved out of band, not inside an open span) | `approval_id` |

**Trace context across a run (R3/AC7/AC8).** `runs.trace_context` (new `jsonb` column) stores the
W3C `traceparent` carrier of whatever created the run:
- An API-started run: `core/engine/service.py`'s `start_run` captures the *currently active* span's
  context (`core/observability/tracing.py`'s `capture_trace_context`) -- the `http.request` span
  `TracingMiddleware` already opened for this request -- so the run's trace is the request's trace.
- A scheduler-fired run: `core/engine/scheduler.py`'s `_fire_if_within_grace` opens a fresh root span
  (`new_root_trace("scheduler.fire", ...)`) and passes *that* carrier to `start_run` explicitly,
  since there is no incoming request to inherit from (AC8's "a scheduled run has a root trace
  created by the scheduler").

Every step attempt's `run` span re-extracts the *same stored carrier* as its parent
(`core/observability/tracing.py`'s `run_span` (with `trace_context=run.trace_context`)), not the previous
step's span -- so a worker restart mid-run (a new process, no ambient span) still produces spans
that join the same trace (AC8's "a worker restart mid-run continues the same trace").

**No raw SQL text, no prompts, no secrets (R3).** Attributes are an explicit, hand-picked allowlist
per span helper (see the table above); nothing free-form is ever attached. `db.query`'s `tables` is
the validated statement's referenced-table set, not the statement text.

## Metrics (R4)
`core/observability/metrics.py` declares every instrument once, at import time (the same
"safe no-op until an SDK is configured" pattern as spans). **Every label is a *kind*, never an
id** -- ids live on span attributes, not metric labels, to keep cardinality bounded regardless of
tenant/run/step count. The one documented exception is `dp_worker_heartbeat_timestamp{worker}`,
where "worker" is the small, slowly-changing set of running worker processes.
`core/observability/metrics.py`'s `assert_labels_not_ids` and
`tests/unit/observability/test_metrics.py` enforce this for every metric name the spec requires.

| Metric | Type | Labels | Recorded in |
| --- | --- | --- | --- |
| `dp_runs_total` | counter | `kind`, `mode`, `status` | `core/engine/runner.py` (started), `core/engine/materialize.py` (terminal) |
| `dp_run_duration_seconds` | histogram | `kind`, `mode` | `core/engine/materialize.py` |
| `dp_steps_total` | counter | `node_type`, `status` | `core/engine/runner.py` |
| `dp_step_duration_seconds` | histogram | `node_type` | `core/engine/runner.py` |
| `dp_engine_overhead_seconds` | histogram | — | `core/engine/runner.py` (time from a step's `step_queue.ready_at` to its first `started_at` -- SPEC-007's target metric) |
| `dp_queue_depth` | gauge | — | `core/engine/scheduler.py`, every tick |
| `dp_queue_oldest_ready_age_seconds` | gauge | — | `core/engine/scheduler.py` |
| `dp_lease_expired_total` | counter | — | `core/engine/runner.py`'s `reap_expired_leases` |
| `dp_retries_total` | counter | `error_class` | `core/engine/runner.py`'s `_fail_attempt` |
| `dp_worker_heartbeat_timestamp` | gauge | `worker` | `apps/worker/main.py`'s `heartbeat_loop` |
| `dp_llm_calls_total` | counter | `provider`, `model`, `status` | `core/llm_gateway/cost.py`'s `record_cost_entry` (the one choke point for every call, including cache hits) |
| `dp_llm_tokens_total` | counter | `provider`, `model`, `direction` | same |
| `dp_llm_cost_usd_total` | counter | `provider`, `model` | same |
| `dp_llm_latency_seconds` | histogram | `provider`, `model` | same |
| `dp_llm_fallbacks_total` | counter | `from_provider`, `to_provider` | `core/llm_gateway/gateway.py`'s `generate` |
| `dp_llm_cache_hits_total` | counter | — | `core/llm_gateway/cost.py` |
| `dp_db_queries_total` | counter | `outcome` (`ok`\|`blocked`\|`error`) | `core/engine/dbcontext.py`'s `run_select` |
| `dp_db_query_duration_seconds` | histogram | — | same |
| `dp_policy_decisions_total` | counter | `rule`, `result` | `core/policy/rules.py`'s `evaluate_all` |
| `dp_approvals_pending` | gauge | — | `core/engine/scheduler.py`, every tick |
| `dp_mcp_calls_total` | counter | `tool_kind`, `status` | declared here; **instrumented by SPEC-013**, which owns `apps/mcp`'s call sites |
| `dp_http_requests_total` | counter | `route`, `method`, `status` | `apps/api/middleware.py`'s `TracingMiddleware` (`route` is the matched route template, e.g. `/v1/runs/{run_id}`, never the raw path) |
| `dp_http_request_duration_seconds` | histogram | `route` | same |

A synthetic-load test (`tests/unit/observability/test_metrics.py`) asserts the full metric list
and the label-cardinality guard; `tests/integration` (testcontainers, in-memory OTel exporters,
needs Docker, untested in this environment -- see this spec's "Implemented" section) is where the
actual emission under load would be exercised end to end.

## Logs (R3/AC10)
`core/observability/logging.py`'s `JSONFormatter` attaches `trace_id`/`span_id` (32/16-hex, no
`0x` prefix -- Grafana's Loki derived-field regex and Tempo's trace-to-logs query both key off this
exact format) whenever a span is active, alongside the existing `tenant_id`/`run_id`/`step_id`/
`request_id`/`user_id` context fields. No span active -> no `trace_id`/`span_id` key at all (never
an empty string), so a log line's absence of the field is itself meaningful.

## System status (R7)
`GET /v1/system/status` (`apps/api/routes/system.py`,
`core/observability/system_status.py`): workers write `worker:<id>` in Redis (TTL 30s, written
every `HEARTBEAT_INTERVAL_SECONDS`) with `started_at`/`concurrency`/`current_steps`; the scheduler
leader writes `scheduler:leader` once per tick. A key aging out past its TTL (a crashed process)
simply stops appearing -- there is no separate "worker died" error path.

## The observability stack (R5)
Compose profile `observability` (`deploy/docker-compose.yml`, off by default; `make
up-observability` / `make down-observability`):

| Service | Image | Role |
| --- | --- | --- |
| `otel-collector` | `otel/opentelemetry-collector-contrib:0.116.0` | Receives OTLP/HTTP (`:4318`) from every process; exports traces to Tempo (OTLP/gRPC) and metrics to its own Prometheus-exposition endpoint (`:8889`), which Prometheus scrapes. |
| `tempo` | `grafana/tempo:2.6.1` | Trace storage; local backend, queried by Grafana. |
| `prometheus` | `prom/prometheus:v2.54.1` | Scrapes the collector every 15s. |
| `loki` | `grafana/loki:3.2.1` | Log storage; filesystem backend. |
| `alloy` | `grafana/alloy:v1.5.1` | Tails every container's stdout (Docker's log driver, via the Docker socket) and ships to Loki. |
| `grafana` | `grafana/grafana:11.3.0` | Datasources, dashboards and alert rules provisioned from `deploy/grafana/provisioning/` and `deploy/grafana/dashboards/`. |

**Log agent decision:** Grafana Alloy, not Promtail. Promtail is in maintenance mode and Grafana's
own documentation (grafana.com/docs/loki, "Promtail is now deprecated and in long-term support
through March 2026") directs new deployments to Alloy's `loki.source.docker` component, which is
what `deploy/alloy/config.alloy` uses. Recorded here per the spec's explicit instruction to confirm
and record this choice.

**Datasources** (`deploy/grafana/provisioning/datasources/datasources.yaml`): Prometheus (default),
Tempo and Loki, with trace-to-logs (Tempo -> Loki, filtered by `trace_id`) and logs-to-trace (Loki's
derived field on the `trace_id` JSON key -> Tempo) both wired.

**Dashboards** (`deploy/grafana/dashboards/*.json`, provisioned via
`deploy/grafana/provisioning/dashboards/dashboards.yaml`):
1. `platform-overview.json` -- runs by status, run duration percentiles, steps by node type, queue
   depth/oldest age, engine overhead percentiles, retries, lease expirations, worker heartbeats.
2. `models-and-cost.json` -- cost per model/provider, tokens, latency percentiles, error rate,
   fallbacks, cache hits, cost-per-run rate.
3. `db-gateway-and-policy.json` -- query rate/duration by outcome, policy decisions by rule/result,
   pending approvals.
4. `mcp-and-api.json` -- MCP calls by tool kind/status, rate-limited calls, API request rate,
   latency and errors by route.

**Alert rules** (`deploy/grafana/alerts.yaml`, provisioned into
`/etc/grafana/provisioning/alerting/`): queue depth > 100 for 10m; no worker heartbeat for 60s;
lease expirations > 0.1/s for 5m; model error rate > 20% for 5m; engine overhead p95 > 50ms for
10m; any approval pending (a coarse presence check -- `docs/runbooks/troubleshooting.md` has the
precise "older than 24 hours" query against `approvals.expires_at`, which Grafana alert rules
can't express directly without a recording rule this spec doesn't add).

`tests/unit/observability/test_grafana_dashboards.py` validates every dashboard JSON parses and
every panel query references a real `dp_*` metric (no Docker needed).
`tests/smoke/test_observability_stack.py` is the rest of AC11 (Grafana's live API, Prometheus
actually scraping, Tempo/Loki receiving data) -- a nightly CI job against a running
`make up-observability`; written but never executed in this environment (no Docker here).

## Cost reconciliation (R8)
`tools/reconcile_costs.py` (`make reconcile-costs -- --from ... --to ... [--csv ...]`): prints the
ledger's per-provider/model totals for a period and, given a provider usage export CSV
(`date,model,input_tokens,output_tokens`), the per-model difference and percentage, exiting
non-zero above 1%. See [docs/runbooks/troubleshooting.md](../runbooks/troubleshooting.md) for each
provider's usage-export page.

## Out of scope (per the spec)
Hard budget stops, per-user cost attribution, chargeback invoicing, long-term metrics storage and
retention tuning, anomaly detection on cost, paging integrations, managed cloud observability
(CloudWatch, Grafana Cloud) wiring.
