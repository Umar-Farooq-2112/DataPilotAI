---
status: implemented
owner: core/builder
last_reviewed: 2026-11-30
purpose: The plain-English workflow builder (SPEC-011 R7/R8).
---
# Builder API

All routes require an admin session (`require_admin`). Every route also carries FastAPI's own
request-validation `422`, whose envelope's `detail`/`details` fields are the same shape as every
other endpoint's; it is not repeated per route below.

## POST /v1/agents/generate

**Purpose:** starts a durable build run (`kind=build`) that turns a plain-English request into a
validated workflow: `build_context -> build_generate -> build_validate -> build_lint -> build_review
-> build_persist` (R7). On success, creates a draft agent with workflow version 1; on failure after
repairs, the run ends `failed` and the last `build_validate` step's output (the last validation
report and the model's draft) is available via `GET /v1/runs/{run_id}` (R8; no API addition beyond
`generate` itself — SPEC-007 owns agent CRUD and `GET /v1/runs/{id}`).
**Auth:** admin session. **Idempotency:** none (each call starts a new run). **Side effects:** starts
an engine run; on success, creates an `agents` row and a `workflows` row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | connection_id | string | yes | — | — |
| body | request | string | yes | 1-2,000 characters | The plain-English request. |
| body | name | string | no | — | The agent's name; defaults to a generated one. |

### Response 202 (`RunStartedOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| run_id | string | yes | The started run's id (`run_...`). |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| Code | Status | When |
| --- | --- | --- |
| not_found | 404 | No connection with that id. |

### Notes
Poll `GET /v1/runs/{run_id}` for progress; once `succeeded`, the `build_persist` step's output holds
`agent_id`, `workflow_id`, `explanation`, `assumptions`, `warnings` (lint, including any
`auto_approval_requested` rewrite) and `review` (the `build_review` step's boolean `satisfies` plus
non-blocking `concerns`). See `docs/knowledge-map/suggestions.md`'s "Plain-English builder" section
for the node-by-node behavior, the repair loop (`BUILDER_MAX_REPAIRS`) and the prompt-injection
defenses (AC7/AC8/AC9). Build/test links: `core/builder/nodes.py` (`build_context`, `build_generate`,
`build_validate`, `build_lint`, `build_review`, `build_persist`), `core/builder/workflow.py`,
`apps/api/routes/suggestions.py`, `tests/unit/builder/`.
