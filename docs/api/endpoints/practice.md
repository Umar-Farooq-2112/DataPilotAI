---
status: implemented
owner: core/practice
last_reviewed: 2026-11-30
purpose: Start a practice run and read its report back (SPEC-012 R6/R7).
---
# Practice API

All routes require an admin session (`require_admin`). Every route also carries FastAPI's own
request-validation `422`, whose envelope's `detail`/`details` fields are the same shape as every
other endpoint's; it is not repeated per route below.

## POST /v1/agents/{agent_id}/practice

**Purpose:** run the agent's latest workflow version (draft if one exists, else the published one)
against a scratch copy of the data it needs, with approvals auto-granted and notifications
captured instead of sent (R6).
**Auth:** admin session.
**Idempotency:** not supported; retrying a failed request starts a second practice run.
**Side effects:** inserts one `runs` row (`mode='practice'`) and its first step; the scratch
database and `practice_reports` row are created and destroyed as the run proceeds (R2/R7/R10).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | agent_id | string | yes | — | The agent to practice. |
| body | input | object (nullable) | no | — | The trigger input, same shape as `POST /v1/agents/{id}/run`. |
| body | limit_items | integer | no | >= 1 | Caps every `for_each` to the first N items (R6); the report shows an estimate for the rest. |
| body | llm | string | no | `real` \| `fake`, default `real` | `fake` routes every `ai_step`/`decide` to the fake provider at zero cost. |
| body | large_table_policy | string | no | `fail` \| `recent`, default `fail` | What to do when a selected table exceeds `PRACTICE_MAX_ROWS_PER_TABLE` (R5). |

### Response 202 (`PracticeRunStartedOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| run_id | string | yes | The new practice run's id (`run_...`); poll `GET /v1/runs/{id}` for status and `GET /v1/runs/{id}/practice-report` once it finishes. |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such agent (`detail` names it) | — |
| 409 | conflict | the agent has no workflow version at all, or its workflow has no single start node | fix the workflow |

### Notes
Code: [apps/api/routes/practice.py](../../../apps/api/routes/practice.py),
[core/practice/](../../../core/practice/),
[core/connectors/postgres/practice_copy.py](../../../core/connectors/postgres/practice_copy.py).
Tests: [tests/unit/practice/](../../../tests/unit/practice/),
[tests/unit/api/test_practice_routes.py](../../../tests/unit/api/test_practice_routes.py),
[tests/unit/blocks/test_practice_prepare.py](../../../tests/unit/blocks/test_practice_prepare.py).
Integration tests (testcontainers, end-to-end copy, source-checksum, kill-recovery, cleanup) are
specified in this spec's test plan but not run in this change (no Docker available; see this
spec's "Implemented" section).

## GET /v1/runs/{run_id}/practice-report

**Purpose:** the practice run's report (R7): verdict, writes with before/after, captured messages,
model calls and cost, and warnings. Survives the scratch copy's deletion (AC12).
**Auth:** admin session. **Idempotency:** n/a (read-only). **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | run_id | string | yes | — | The practice run to read the report for. |

### Response 200 (`PracticeReportOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| run_id | string | yes | — |
| report | object | yes | `verdict` (`would_succeed` \| `would_fail`), `failing_step_id`, `failing_error`, `duration_seconds`, `cost_usd`, `model_calls` (per `ai_step`/`decide`), `writes` (`counts_by_table`, `rows_by_table`, `truncated_by_table`), `messages` (captured `notify` calls, up to 50), `messages_truncated`, `approvals_required` (auto-granted approvals), `policy_blocks`, `warnings` (`subset_data`, `type_downgraded`, `not_copied`, `limited_items`). |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such run, or the run has no report yet (still running, or never a practice run) | poll again once the run finishes |

### Notes
Code: [apps/api/routes/practice.py](../../../apps/api/routes/practice.py),
[core/practice/report.py](../../../core/practice/report.py),
[core/practice/hooks.py](../../../core/practice/hooks.py) (builds the report when the run finishes).
