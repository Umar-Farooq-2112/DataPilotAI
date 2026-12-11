---
status: implemented
owner: core/undo
last_reviewed: 2026-11-30
purpose: Plan and execute undo for one write step (SPEC-009 R8/R10).
---
# Undo API

All routes require an admin session (`require_admin`). Every route also carries FastAPI's own
request-validation `422`, whose envelope's `detail`/`details` fields are the same shape as every
other endpoint's; it is not repeated per route below.

## GET /v1/steps/{step_id}/undo

**Purpose:** the undo plan for a write step: counts of its `undo_log` entries by status, without
changing anything.
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | step_id | string | yes | — | A `db_write` step (its `undo_ref`). |

### Response 200 (`UndoPlanOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| step_id | string | yes | — |
| none | integer | yes | Entries not yet undone. |
| undone | integer | yes | Entries already restored. |
| conflict | integer | yes | Entries that could not be restored (row changed/removed since). |
| total | integer | yes | `none + undone + conflict`. |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | No step with that id. | Stop. |
| 409 | conflict | The step's write was never applied (no `undo_log` entries exist). | Nothing to undo. |

## POST /v1/steps/{step_id}/undo

**Purpose:** restore every `undo_status='none'` entry for this step: an updated row goes back to
its recorded `before` value; an inserted row is deleted — both only if the row's current value
still matches the recorded `after` image (ADR-008's compare-and-set).
**Auth:** admin session. **Idempotency:** already-`undone` entries are skipped, so a repeated call
is safe and reports the same (or a smaller, if other entries newly conflict) set. **Side
effects:** writes customer-database rows, updates `undo_log.undo_status`/`undone_at`, audits the
action.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | step_id | string | yes | — | — |
| body | confirm | boolean | yes | must be `true` | A confirm dialog in the UI states the row count first. |

Example request (JSON):
```json
{"confirm": true}
```

### Response 200 (`UndoResultOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| undone | integer | yes | Rows successfully restored by this call. |
| conflicts | array of objects | yes | One per conflicting row: `{primary_key, detail}` — `detail` is `no_delete_privilege` for an insert the write login cannot `DELETE`, otherwise "row changed or removed since the write". |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 400 | validation_failed | `confirm` is not `true`. | Show the confirm dialog again. |
| 404 | not_found | No step with that id. | Stop. |
| 409 | conflict | The step's write was never applied. | Nothing to undo. |
| 409 | undo_order | A later step of the same run still has un-undone writes ("undo the later steps first", naming that step); checked before the customer database is touched. | Undo the named later step first. |

### Notes
The platform never issues `DELETE` for agent-authored SQL (SPEC-009 R1) — only this endpoint's
undo-of-an-insert path does, and only against the exact row the platform itself inserted. See
`docs/engine/policy-approvals-undo.md` and ADR-008.
