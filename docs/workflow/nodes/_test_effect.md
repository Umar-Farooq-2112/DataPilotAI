---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `_test_effect` (version 1), generated tables plus hand-written behavior.
---
# `_test_effect` (version 1)

**Purpose:** Test-only: records one idempotent side effect.
**Category:** output
**Side effects:** writes_database
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| fingerprint | str | yes |  | MinLen(min_length=1) |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "fingerprint": "test"
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| ran | bool | yes |  |  |  |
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
