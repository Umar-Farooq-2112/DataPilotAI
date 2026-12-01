---
status: implemented
owner: core/engine
last_reviewed: 2026-11-29
purpose: List/inspect runs and steps, fetch an offloaded payload, and cancel a run (SPEC-007 R13).
---
# Runs API

All routes require an admin session (`require_admin`). Every route also carries FastAPI's own
request-validation `422`, whose envelope's `detail`/`details` fields are the same shape as every
other endpoint's; it is not repeated per route below.

## GET /v1/runs

**Purpose:** list runs, filterable by agent, status, mode and kind, newest first.
**Auth:** admin session. **Idempotency:** n/a. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| query | agent_id | string | no | — | Filter to one agent's runs. |
| query | status | string | no | one of `runs.status` | Filter by status. |
| query | mode | string | no | `practice` \| `live` | Filter by mode. |
| query | kind | string | no | `agent` \| `analysis` \| `build` \| `suggest` \| `tool` | Filter by kind. |
| query | limit | integer | no | 1-200, default 50 | Page size (cursor pagination is not implemented in v1; see Notes). |

### Response 200 (`RunOut[]`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | The run's id (`run_...`). |
| kind | string | yes | `agent` \| `analysis` \| `build` \| `suggest` \| `tool`. |
| agent_id | string (nullable) | yes | `null` for a non-`agent` kind. |
| workflow_id | string (nullable) | yes | `null` for a non-`agent` kind. |
| mode | string | yes | `practice` \| `live`. |
| trigger_type | string | yes | `schedule` \| `manual`. |
| status | string | yes | `runs.status`. |
| cost_usd | number | yes | The run's own cost ledger total (not including steps; see `total_cost_usd` on the detail route). |
| over_budget | boolean | yes | SPEC-014 R2: `true` once the workflow's `budget.max_usd_per_run` has been exceeded (advisory only; the run is never stopped). |
| started_at | string (date-time, nullable) | yes | — |
| ended_at | string (date-time, nullable) | yes | — |
| error_code | string (nullable) | yes | — |
| error | string (nullable) | yes | — |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
None beyond the standard `detail` envelope for malformed requests.

### Notes
v1 uses a plain `limit` (no cursor token) — there is no pagination precedent elsewhere in this
codebase yet either (SPEC-005's list endpoints return everything); a cursor can be added without
breaking this shape once the run count makes it necessary.

## GET /v1/runs/{run_id}

**Purpose:** one run's detail: header fields, every step (in creation order) with its attempts, and
the total cost.
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | run_id | string | yes | — | The run to fetch. |

### Response 200 (`RunDetailOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| run | object | yes | `RunOut` (see `GET /v1/runs`). |
| steps | array of objects | yes | `StepOut`, each with: id, parent_step_id, node_id, node_type, item_index, attempt, status, branch, cost_usd, started_at, ended_at, error, has_input, has_output, attempts. |
| total_cost_usd | number | yes | `run.cost_usd` plus every step's `cost_usd`. |

Each step's `attempts` is an array of `StepAttemptOut`: attempt, worker_id, started_at, ended_at,
outcome, error. `has_input`/`has_output` tell the UI whether to lazy-load the payload via
`GET /v1/steps/{id}/payload/{kind}` rather than embedding potentially large JSON inline.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such run (`detail` names it) | — |

## GET /v1/steps/{step_id}/payload/{kind}

**Purpose:** resolve a step's `input` or `output`, whether it was stored inline or offloaded to
object storage (R1/AC13).
**Auth:** admin session. **Side effects:** none (a storage read only).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | step_id | string | yes | — | The step to fetch a payload for. |
| path | kind | string | yes | `input` \| `output` | Which payload to fetch. |

### Response 200 (`PayloadOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| payload | object | yes | The resolved JSON (`{}` if the step never recorded one). |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such step (`detail` names it) | — |

## POST /v1/runs/{run_id}/cancel

**Purpose:** cancel a run (R10): pending/waiting steps are skipped and their queue rows dropped; a
running step finishes its attempt but its result is discarded; the run becomes `cancelled` once
nothing is still running.
**Auth:** admin session.
**Idempotency:** calling it again on an already-`cancelled` run is a harmless no-op.
**Side effects:** `runs.cancel_requested = true`, pending/waiting `steps.status = 'skipped'`, their
`step_queue` rows deleted; audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | run_id | string | yes | — | The run to cancel. |

### Response 200 (`RunOut`)
id, kind, agent_id, workflow_id, mode, trigger_type, status, cost_usd, over_budget, started_at,
ended_at, error_code, error (see `GET /v1/runs`) — `status` is either `cancelled` already or still
`running` until its in-flight step ends.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such run (`detail` names it) | — |

### Notes
Code: [apps/api/routes/runs.py](../../../apps/api/routes/runs.py),
[core/engine/service.py](../../../core/engine/service.py),
[core/engine/materialize.py](../../../core/engine/materialize.py),
[core/engine/storage.py](../../../core/engine/storage.py). Tests:
[tests/integration/test_engine_runtime.py](../../../tests/integration/test_engine_runtime.py),
[tests/integration/test_agents_and_runs_api.py](../../../tests/integration/test_agents_and_runs_api.py).
