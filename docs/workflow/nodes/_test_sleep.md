---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `_test_sleep` (version 1), generated tables plus hand-written behavior.
---
# `_test_sleep` (version 1)

**Purpose:** Test-only: sleeps for a configurable duration.
**Category:** flow
**Side effects:** none
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| seconds | float | no | 0.0 | Ge(ge=0); Le(le=120) |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "seconds": 0
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| slept_seconds | float | yes |  |  |  |
<!-- /generated -->

## Behavior
Implemented by the durable engine (SPEC-007); this spec only defines the config/output shape and
registers the node type.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| (defined in SPEC-007) | | |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
