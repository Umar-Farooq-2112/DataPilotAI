---
status: implemented
owner: platform
last_reviewed: 2026-12-01
purpose: Debugging a live problem using traces and dashboards (SPEC-014), and where to find each LLM provider's usage-export page for cost reconciliation.
---
# Troubleshooting with traces and dashboards

This runbook assumes the `observability` Compose profile is running
(`make up-observability`; see [docs/runbooks/local-dev.md](local-dev.md)) and that
`OTEL_EXPORTER_OTLP_ENDPOINT` is set, so traces and metrics are actually being exported. With it
unset, skip straight to the structured JSON logs (`docker compose logs api worker mcp`), which are
always available regardless of export.

## "A run is slow or stuck"
1. Open the run in the web app (`/runs/{id}`) and copy its id.
2. In Grafana, open Tempo (Explore -> Tempo) and search by `run_id=<id>` (an attribute on every
   `run`/`step`/`db.query`/`llm.call` span -- see
   [docs/architecture/observability.md](../architecture/observability.md)'s span-tree diagram).
3. The trace shows, in order: the `http.request` span that started it (or the `scheduler.fire`
   root, for a scheduled run), one `run` span per step attempt, and each step's `db.query`/
   `llm.call`/`policy.evaluate` children with their durations. The slow hop is visually obvious as
   the widest span.
4. If a `db.query` span is slow: cross-reference `sql_hash` against the **Database gateway and
   policy** dashboard's query-duration panel, filtered by that hash's recent history; the span's
   `tables` attribute names what it touched (never the raw SQL text, per R3).
5. If an `llm.call` span is slow or erroring: check the **Models and cost** dashboard's latency and
   error-rate panels for that `provider`/`model`, and `dp_llm_fallbacks_total` for whether the
   gateway was already falling back.
6. Logs: every log line emitted while that trace was active carries the same `trace_id`; from a
   span in Tempo, "Logs for this span" jumps straight to them in Loki (the datasource's
   trace-to-logs link).

## "The queue is backing up"
Check the **Platform overview** dashboard: `dp_queue_depth` and
`dp_queue_oldest_ready_age_seconds`. If depth is growing with workers apparently healthy
(`dp_worker_heartbeat_timestamp` recent for every expected worker), check
`dp_engine_overhead_seconds`'s p95/p99 -- a spike there means steps are becoming ready faster than
workers can claim them (scale `WORKER_CONCURRENCY` or add worker replicas), not that individual
steps are slow (that shows up in `dp_step_duration_seconds` instead).

## "Approvals are piling up"
`dp_approvals_pending` on the **Database gateway and policy** dashboard is a coarse presence count;
for the actual overdue list, query the platform database directly:
```sql
select id, run_id, step_id, expires_at
from approvals
where status = 'pending' and expires_at < now() - interval '24 hours'
order by expires_at;
```
(`GET /v1/approvals?status=pending` from the API gives the same list with full detail.)

## "A budget notification fired (or didn't)"
Budgets are advisory only (SPEC-014 R2): check `GET /v1/costs/summary`'s `budgets` array for the
current `spend_usd` vs `limit_usd`/`warn_pct`, and the `notifications` table
(`kind IN ('budget_warning', 'budget_exceeded')`) for what was actually sent. The evaluator runs in
the scheduler leader every 5 minutes (`core/engine/scheduler.py`'s `_maybe_evaluate_budgets`); if
nothing has fired, confirm a leader currently exists via `GET /v1/system/status`'s `scheduler`
field.

## Cost reconciliation against a provider's own usage export
`tools/reconcile_costs.py` (`make reconcile-costs -- --from ... --to ... --csv export.csv`)
compares the ledger to a CSV (`date,model,input_tokens,output_tokens`) you export from the
provider's own usage/billing page:

| Provider | Usage page (as of this writing; check the provider's current docs) |
| --- | --- |
| OpenAI | platform.openai.com -> Usage -> Export |
| Anthropic | console.anthropic.com -> Usage -> Export CSV |
| Google (Gemini) | Google Cloud Console -> Billing -> Reports, filtered to the Vertex AI/Generative Language API SKU |

A >1% difference on any model is printed and the tool exits non-zero; investigate the biggest
offenders first (usually a model whose `model_prices` row is stale or missing -- see
`GET /v1/costs/summary`'s `price_coverage_warnings`).

## No traces/metrics appear at all
- Confirm `OTEL_EXPORTER_OTLP_ENDPOINT` is set in `.env` *and* that `api`/`worker`/`mcp` were
  restarted after setting it (`make down && make up`) -- it's read once at process start.
  With it empty, this is expected (R6/AC12): everything still runs and logs, nothing is exported.
- `docker compose -f deploy/docker-compose.yml --profile observability logs otel-collector`: a
  connection refused from the application processes usually means the endpoint host doesn't
  resolve from inside their container network (use the service name `otel-collector`, not
  `localhost`).
- Prometheus's own Targets page (http://localhost:9090/targets) shows whether it's actually
  scraping the collector.
