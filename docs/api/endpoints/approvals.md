---
status: implemented
owner: core/policy
last_reviewed: 2026-11-30
purpose: List, inspect and decide approvals (SPEC-009 R10).
---
# Approvals API

All routes require an admin session (`require_admin`). Every route also carries FastAPI's own
request-validation `422`, whose envelope's `detail`/`details` fields are the same shape as every
other endpoint's; it is not repeated per route below.

## GET /v1/approvals

**Purpose:** list approvals, filterable by status and run, newest first.
**Auth:** admin session. **Idempotency:** n/a. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| query | status | string | no | `pending` \| `approved` \| `rejected` \| `expired` | Filter by status. |
| query | run_id | string | no | — | Filter to one run's approvals. |
| query | before_id | string | no | — | Cursor: only approvals created before this one. |
| query | limit | integer | no | 1-200, default 50 | Page size. |

### Response 200 (`ApprovalOut[]`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | The approval's id (`apr_...`). |
| run_id | string | yes | — |
| step_id | string | yes | The suspended step's id; also the `undo_ref` for a `db_write` step once applied. |
| action | object | yes | For `db_write`: `{kind, sql, statement_kind, table, pk_columns, params, select_before_sql, policy_reasons}` — `policy_reasons` is the policy engine's `Reason[]` (`rule`, `code`, `message`, `details`) explaining why approval was needed. For the `approval` node: `{kind: "manual_approval", message}`. |
| preview | object | yes | The `WritePreview` (statement_kind, table, affected_count, rows, truncated, key_set_hash, rule_results) for `db_write`; `{}` for a manual approval. |
| status | string | yes | `pending` \| `approved` \| `rejected` \| `expired`. |
| decided_by | string (nullable) | yes | — |
| decided_at | string (date-time, nullable) | yes | — |
| reason | string (nullable) | yes | The decider's reason, or `run_cancelled`/`superseded` when the platform set it. |
| expires_at | string (date-time) | yes | — |
| created_at | string (date-time) | yes | — |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
None beyond the standard `detail` envelope for malformed requests.

### Notes
Cursor pagination follows `created_at desc, id desc`; pass the last row's `id` as `before_id` to
page further.

## GET /v1/approvals/{approval_id}

**Purpose:** one approval's full detail: statement, table, row counts, preview rows and rule
results, policy reasons.
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | approval_id | string | yes | — | The approval to fetch. |

### Response 200 (`ApprovalOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | — |
| run_id | string | yes | — |
| step_id | string | yes | — |
| action | object | yes | See `GET /v1/approvals`. |
| preview | object | yes | See `GET /v1/approvals`. |
| status | string | yes | — |
| decided_by | string (nullable) | yes | — |
| decided_at | string (date-time, nullable) | yes | — |
| reason | string (nullable) | yes | — |
| expires_at | string (date-time) | yes | — |
| created_at | string (date-time) | yes | — |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | No approval with that id in this tenant. | Stop; it was never created or the id is wrong. |

## POST /v1/approvals/{approval_id}/decide

**Purpose:** approve or reject a pending approval; resumes the suspended step.
**Auth:** admin session. **Idempotency:** a repeated identical decision is a no-op (returns the
already-decided row); a conflicting one is `409`. **Side effects:** writes `approvals.status`/
`decided_by`/`decided_at`/`reason`, audits the decision, and signals the engine to resume the
step (`approve` continues to apply/output; `reject` fails the step with `approval_rejected`).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | approval_id | string | yes | — | — |
| body | decision | string | yes | `approve` \| `reject` | — |
| body | reason | string | no | — | Shown in the audit log and the approval row. |

Example request (JSON):
```json
{"decision": "approve", "reason": "looks right"}
```

### Response 200 (`ApprovalOut`)
Same shape as `GET /v1/approvals/{approval_id}`: `id`, `run_id`, `step_id`, `action`, `preview`,
`status`, `decided_by`, `decided_at`, `reason`, `expires_at`, `created_at` — after the decision.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | No approval with that id. | Stop. |
| 409 | conflict | The approval is no longer `pending` and the decision conflicts with what was already recorded. | Refresh and show the recorded decision. |

### Notes
See `docs/engine/policy-approvals-undo.md` for the full write path and
`docs/api/endpoints/undo.md` for undoing an applied write.
