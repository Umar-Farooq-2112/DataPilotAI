---
status: implemented
owner: apps/api
last_reviewed: 2026-12-01
purpose: Cost API (SPEC-014 R1) -- spend by group, the costs dashboard summary, and a run's per-step cost breakdown.
---
# Costs API

## GET /v1/costs

**Purpose:** spend over a date range, grouped by agent, run, model, provider, day or purpose.
**Auth:** admin session (`require_admin`).
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| query | group_by | string | no (default `model`) | one of `agent`, `run`, `model`, `provider`, `day`, `purpose` | how to bucket the totals |
| query | from | string (date-time) | no (default: start of today UTC) | — | range start, inclusive |
| query | to | string (date-time) | no (default: now) | — | range end, exclusive; range cannot exceed 366 days |
| query | agent_id | string | no | — | filter to one agent |
| query | run_id | string | no | — | filter to one run |
| query | mode | string | no | `practice` or `live` | filter by run mode |

Example request: `GET /v1/costs?group_by=model&from=2026-11-01T00:00:00Z&to=2026-12-01T00:00:00Z`

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| total_usd | number | yes | Sum of `usd` across every group. |
| calls | integer | yes | Sum of `calls` across every group. |
| tokens_in | integer | yes | Sum of input tokens. |
| tokens_out | integer | yes | Sum of output tokens. |
| cached_tokens | integer | yes | Sum of cached input tokens. |
| groups | array of object | yes | One entry per `group_by` key: `key`, `label`, `usd`, `calls`, `tokens_in`, `tokens_out`, `cached_tokens`, `avg_latency_ms` (nullable), `error_rate`. `group_by=day` zero-fills every day in the range, even with no calls that day. |

Example response:
```json
{"total_usd": 12.5, "calls": 40, "tokens_in": 12000, "tokens_out": 4000, "cached_tokens": 500,
 "groups": [{"key": "gpt-5", "label": "gpt-5", "usd": 12.5, "calls": 40, "tokens_in": 12000,
             "tokens_out": 4000, "cached_tokens": 500, "avg_latency_ms": 820.0, "error_rate": 0.0}]}
```

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | unauthenticated | no session | sign in |
| 422 | invalid_range | `to <= from`, or the range exceeds 366 days | fix the date range |

### Notes
Code: [apps/api/routes/costs.py](../../../apps/api/routes/costs.py),
[core/observability/costs.py](../../../core/observability/costs.py). Tests:
[tests/unit/observability/test_costs.py](../../../tests/unit/observability/test_costs.py).
Queries use `cost_entries (tenant_id, created_at)` and the new
`cost_entries (tenant_id, provider, model, created_at)` composite index
(see [docs/architecture/data-model.md](../../architecture/data-model.md)).

## GET /v1/costs/summary

**Purpose:** the Costs dashboard's summary cards: spend today/7d/30d/month-to-date, top 5 agents
and models (last 30 days), budget status, and price-coverage warnings.
**Auth:** admin session (`require_admin`).
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| today_usd | number | yes | Spend since midnight UTC. |
| last_7d_usd | number | yes | Spend over the trailing 7 days. |
| last_30d_usd | number | yes | Spend over the trailing 30 days. |
| month_to_date_usd | number | yes | Spend since the 1st of the current UTC month. |
| top_agents | array of object | yes | Up to 5 `CostGroup`s (see `GET /v1/costs`), by agent, last 30 days. |
| top_models | array of object | yes | Up to 5 `CostGroup`s, by model, last 30 days. |
| budgets | array of object | yes | One entry per budget: `id`, `scope`, `agent_id`, `period`, `limit_usd`, `warn_pct`, `enabled`, `spend_usd` (current period spend). |
| price_coverage_warnings | array of object | yes | `{provider, model}` pairs that billed tokens in the last 30 days but recorded `$0` (no `model_prices` row covers them). |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | unauthenticated | no session | sign in |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Notes
Code: [apps/api/routes/costs.py](../../../apps/api/routes/costs.py).

## GET /v1/costs/runs/{run_id}

**Purpose:** per-step, per-model-call cost breakdown for one run.
**Auth:** admin session (`require_admin`).
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | run_id | string | yes | must reference an existing run in this tenant | the run |

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| run_id | string | yes | Echo of the path parameter. |
| total_usd | number | yes | Sum of every step's cost (recomputed from `cost_entries`; equals `run_cost_usd`). |
| run_cost_usd | number | yes | `runs.cost_usd` as last persisted by the engine. |
| steps | array of object | yes | One entry per step with at least one call: `step_id`, `node_type` (nullable), `usd`, `calls` (array of `{step_id, provider, model, tokens_in, tokens_out, cached_tokens, usd, latency_ms, status, created_at}`). |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | unauthenticated | no session | sign in |
| 404 | not_found | no run with that id in this tenant (`detail` names it) | check the id |

### Notes
`total_usd` equals `run_cost_usd` by construction: both are derived from the same
`cost_entries` rows (`core/engine/materialize.py` recomputes `runs.cost_usd`/`steps.cost_usd`
from the ledger every time a step finishes -- AC3).
