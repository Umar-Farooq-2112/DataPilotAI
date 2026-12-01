---
status: implemented
owner: apps/api
last_reviewed: 2026-12-01
purpose: Budgets API (SPEC-014 R2) -- advisory spend limits per tenant or agent, warned at `warn_pct` and 100% of a day or month.
---
# Budgets API

Budgets are **advisory only in v1**: exceeding one never blocks a run or an LLM call, only
creates an in-app notification. See [costs.md](costs.md) for the per-run `budget.max_usd_per_run`
over-budget badge, which is a separate, workflow-level mechanism.

## GET /v1/budgets

**Purpose:** list every budget for this tenant, with the current period's spend.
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
| id | string | yes | `bud_...` id. |
| scope | string | yes | `tenant` or `agent`. |
| agent_id | string | no (null for `scope=tenant`) | the agent this budget limits. |
| period | string | yes | `day` or `month`. |
| limit_usd | number | yes | The advisory limit. |
| warn_pct | integer | yes | Percent of `limit_usd` that triggers a `budget_warning` notification (default 80). |
| enabled | boolean | yes | Disabled budgets are never evaluated. |
| spend_usd | number | yes | Spend so far in the current period. |

Returns an array of the object above.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | unauthenticated | no session | sign in |

### Notes
Code: [apps/api/routes/budgets.py](../../../apps/api/routes/budgets.py),
[core/observability/budgets.py](../../../core/observability/budgets.py).

## PUT /v1/budgets

**Purpose:** create or update the budget for a `(scope, agent_id, period)` (upsert).
**Auth:** admin session (`require_admin`).
**Idempotency:** naturally idempotent: the same body always resolves to the same row (unique on
`(tenant_id, scope, agent_id, period)`).
**Side effects:** writes one `budgets` row and one `budget.create`/`budget.update` audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | scope | string | yes | `tenant` or `agent` | — |
| body | agent_id | string | required if `scope=agent` | — | the agent to limit |
| body | period | string | yes | `day` or `month` | — |
| body | limit_usd | number | yes | — | the advisory limit |
| body | warn_pct | integer | no (default 80) | — | warning threshold |
| body | enabled | boolean | no (default true) | — | — |

Example request:
```json
{"scope": "tenant", "agent_id": null, "period": "day", "limit_usd": 50, "warn_pct": 80, "enabled": true}
```

### Response 200
Same shape as `GET /v1/budgets`'s array entry: `id`, `scope`, `agent_id`, `period`, `limit_usd`,
`warn_pct`, `enabled`, `spend_usd`.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | unauthenticated | no session | sign in |
| 403 | csrf_failed | missing/invalid CSRF token | resend with the current token |
| 422 | — (validation error envelope, `detail` lists the issues) | bad body (e.g. `scope=agent` with no `agent_id`) | fix the body |

### Notes
Code: [apps/api/routes/budgets.py](../../../apps/api/routes/budgets.py).

## DELETE /v1/budgets/{budget_id}

**Purpose:** remove a budget; it stops being evaluated immediately.
**Auth:** admin session (`require_admin`).
**Idempotency:** a second delete of an already-deleted id returns 404, not an error about "already
deleted" -- safe to retry once, not to call twice expecting the same success.
**Side effects:** deletes one `budgets` row and writes one `budget.delete` audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | budget_id | string | yes | must reference an existing budget in this tenant | — |

### Response 204
No body. (A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | unauthenticated | no session | sign in |
| 403 | csrf_failed | missing/invalid CSRF token | resend with the current token |
| 404 | not_found | no budget with that id in this tenant (`detail` names it) | check the id |

### Notes
Code: [apps/api/routes/budgets.py](../../../apps/api/routes/budgets.py).
