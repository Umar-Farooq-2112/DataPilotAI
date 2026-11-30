---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `_test_suspend` (version 1), generated tables plus hand-written behavior.
---
# `_test_suspend` (version 1)

**Purpose:** Test-only: suspends once, returns the signal payload once resumed.
**Category:** human
**Side effects:** waits_for_human
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| kind | str | no | 'test' | MinLen(min_length=1) |  |
| ref | str | no | 'test_ref' | MinLen(min_length=1) |  |
| timeout | int | no | 600 | Ge(ge=1) |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "kind": "test",
  "ref": "test_ref",
  "timeout": 600
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| signal | dict[str, Any] | no |  |  |  |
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
