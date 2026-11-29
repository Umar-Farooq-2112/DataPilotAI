---
status: approved
owner: core/blocks
last_reviewed: 2026-11-30
purpose: Node doc for `approval` (version 1), generated tables plus hand-written behavior.
---
# `approval` (version 1)

**Purpose:** Waits for a person to approve or reject, or until the timeout expires.
**Category:** human
**Side effects:** waits_for_human
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| message | str | yes |  | MinLen(min_length=1); MaxLen(max_length=1000) |  |
| timeout | str | no | '7d' | pattern='^\\d+[smhd]$' |  |
| on_timeout | Literal[reject, expire] | no | 'reject' |  |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "message": "Follow up on {{ find.row_count }} stuck orders?",
  "timeout": "7d",
  "on_timeout": "reject"
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| decision | Literal[approved, rejected, expired] | yes |  |  |  |
| decided_by | str \\| null | no | None |  |  |
| reason | str \\| null | no | None |  |  |
<!-- /generated -->

## Behavior
Renders `message` (template substitution, R6), creates an `approvals` row (no SQL, no preview —
just the message) and waits for a human decision without holding a worker (the step moves to
`waiting_approval`; SPEC-007 R9/SPEC-009 R5). `POST /v1/approvals/{id}/decide` resumes it: output
`decision` is `approved` or the step fails with `approval_rejected`. If `timeout` elapses first
(ADR-009), `on_timeout: reject` fails the step with `approval_expired`; `on_timeout: expire` lets
the run continue with output `{"decision": "expired"}`.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| `approval_rejected` | no | a human rejected the approval |
| `approval_expired` | no | `timeout` elapsed and `on_timeout` is `reject` (the default) |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
