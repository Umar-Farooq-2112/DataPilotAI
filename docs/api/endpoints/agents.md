---
status: implemented
owner: core/engine
last_reviewed: 2026-11-29
purpose: Create, publish, pause/resume and run an agent (SPEC-007 R12).
---
# Agents API

All routes require an admin session (`require_admin`) and write an audit row on every state change.
Every route also carries FastAPI's own request-validation `422` (a malformed body/path/query),
whose envelope's `details` array uses `field`/`issue` the same as every other endpoint's `detail`
message; it is not repeated per route below.

## POST /v1/agents

**Purpose:** create an agent from a workflow JSON, with workflow version 1 as a `draft`.
**Auth:** admin session.
**Idempotency:** not supported; retrying a failed request creates a second agent.
**Side effects:** inserts one `agents` row and one `workflows` row (version 1, `draft`); writes an
audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | name | string | yes | — | The agent's display name. |
| body | connection_id | string | yes | must reference an existing connection | The database the agent runs against. |
| body | definition | object | yes | must pass `POST /v1/workflows/validate` | The workflow JSON (R6). |

### Response 201 (`AgentOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | The new agent's id (`agt_...`). |
| name | string | yes | — |
| connection_id | string | yes | — |
| status | string | yes | `draft` immediately after creation. |
| current_workflow | object (nullable, `WorkflowOut`) | yes | id, version, schema_version, definition, status, published_at. |
| trigger | object (nullable, `TriggerSummaryOut`) | yes | type, next_fire_at, enabled; `null` until published. |
| last_practice | object (nullable, `LastPracticeOut`) | yes | `run_id`, `status`, `finished_at`, `verdict` of the most recent practice run (SPEC-012 R8); `null` if never practiced. Only populated by `GET /v1/agents/{agent_id}`, always `null` elsewhere. |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | `connection_id` does not exist | fix the connection id |
| 422 | validation_failed | `definition` fails `validate()` (`detail`/`details` list the issues) | show `details` by JSON pointer and fix |

### Notes
Code: [apps/api/routes/agents.py](../../../apps/api/routes/agents.py). Tests:
[tests/integration/test_engine_runtime.py](../../../tests/integration/test_engine_runtime.py),
[tests/integration/test_agents_and_runs_api.py](../../../tests/integration/test_agents_and_runs_api.py).

## GET /v1/agents

**Purpose:** list every agent in the tenant.
**Auth:** admin session. **Idempotency:** n/a (read-only). **Side effects:** none.

### Request
No parameters.

### Response 200 (`AgentOut[]`)
Same fields as `POST /v1/agents`'s response: id, name, connection_id, status, current_workflow,
trigger.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
None beyond the standard `detail` envelope for malformed requests.

## GET /v1/agents/{agent_id}

**Purpose:** one agent's detail, including its current workflow and trigger summary.
**Auth:** admin session. **Idempotency:** n/a. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | agent_id | string | yes | — | The agent to fetch. |

### Response 200 (`AgentOut`)
id, name, connection_id, status, current_workflow, trigger, last_practice (see `POST /v1/agents`).

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no agent with that id in this tenant (`detail` names it) | show a 404 page |

## PUT /v1/agents/{agent_id}/workflow

**Purpose:** save a new **draft** workflow version (R12: "previous drafts kept; published versions
immutable").
**Auth:** admin session.
**Idempotency:** not supported; each call creates version N+1.
**Side effects:** inserts one new `workflows` row; writes an audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | agent_id | string | yes | — | The agent to save a draft for. |
| body | definition | object | yes | must pass validation | The new draft's workflow JSON. |

### Response 200 (`WorkflowOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | The new draft workflow's id (`wf_...`). |
| version | integer | yes | One more than the agent's highest existing version. |
| schema_version | integer | yes | From the definition. |
| definition | object | yes | The saved definition. |
| status | string | yes | Always `draft`. |
| published_at | string (date-time, nullable) | yes | `null` for a draft. |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such agent (`detail` names it) | — |
| 422 | validation_failed | `definition` fails validation (`detail` summarizes) | show errors by pointer |

## POST /v1/agents/{agent_id}/publish

**Purpose:** validate the latest draft, mark it `published` (immutable from then on), make it the
agent's `current_workflow`, set the agent `live`, and upsert its `triggers` row (R11).
**Auth:** admin session.
**Idempotency:** not supported (re-publishing the same already-published draft is a no-op in
practice since there is no newer draft to publish, but is not itself idempotent by key).
**Side effects:** updates the draft's `status`/`published_at`, the agent's `status`/`current_workflow_id`,
and the `triggers` row's `next_fire_at`; writes an audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | agent_id | string | yes | — | The agent to publish. |

### Response 200 (`AgentOut`)
id, name, connection_id, status, current_workflow, trigger, last_practice.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such agent (`detail` names it) | — |
| 409 | conflict | the agent has no draft to publish | create a draft first |
| 422 | validation_failed | the draft fails validation (`detail` summarizes) | fix it and save a new draft |

## POST /v1/agents/{agent_id}/pause

**Purpose:** disable the agent's trigger without touching its published workflow.
**Auth:** admin session. **Side effects:** `agents.status = 'paused'`, `triggers.enabled = false`;
audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | agent_id | string | yes | — | The agent to pause. |

### Response 200 (`AgentOut`)
id, name, connection_id, status, current_workflow, trigger, last_practice.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such agent (`detail` names it) | — |
| 409 | conflict | the agent is not currently `live` | — |

## POST /v1/agents/{agent_id}/resume

**Purpose:** re-enable a paused agent's trigger, with `next_fire_at` recomputed into the future.
**Auth:** admin session. **Side effects:** `agents.status = 'live'`, `triggers.enabled = true` with a
fresh `next_fire_at`; audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | agent_id | string | yes | — | The agent to resume. |

### Response 200 (`AgentOut`)
id, name, connection_id, status, current_workflow, trigger, last_practice.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such agent (`detail` names it) | — |
| 409 | conflict | the agent is not currently `paused` | — |

## POST /v1/agents/{agent_id}/run

**Purpose:** start a manual run of the agent's **published** workflow (R12), validating `input`
against the manual trigger's `input_schema` when one is set.
**Auth:** admin session.
**Idempotency:** not supported at this endpoint; `engine.start_run`'s own `idempotency_key` is for
the scheduler (R11), not manual runs.
**Side effects:** inserts one `runs` row and its first `steps`/`step_queue` row; audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | agent_id | string | yes | — | The agent to run. |
| body | input | object (nullable) | no | must satisfy the trigger's `input_schema` if present | The manual trigger's input. |

### Response 202 (`RunStartedOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| run_id | string | yes | The new run's id (`run_...`); poll `GET /v1/runs/{run_id}`. |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such agent (`detail` names it) | — |
| 409 | conflict | the agent has no published workflow (`draft`) | publish first |
| 400 | validation_failed | `input` is missing a field `input_schema` requires (`detail` names it) | fix the input |

## GET /v1/agents/{agent_id}/versions

**Purpose:** list every workflow version for the agent, newest first.
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | agent_id | string | yes | — | The agent whose versions to list. |

### Response 200 (`WorkflowOut[]`)
id, version, schema_version, definition, status, published_at (see `PUT .../workflow`).

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such agent (`detail` names it) | — |

### Notes
Code: [apps/api/routes/agents.py](../../../apps/api/routes/agents.py),
[core/engine/service.py](../../../core/engine/service.py),
[core/triggers/service.py](../../../core/triggers/service.py). Tests:
[tests/integration/test_engine_runtime.py](../../../tests/integration/test_engine_runtime.py),
[tests/integration/test_agents_and_runs_api.py](../../../tests/integration/test_agents_and_runs_api.py).
