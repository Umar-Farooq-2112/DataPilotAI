---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `manual` (version 1), generated tables plus hand-written behavior.
---
# `manual` (version 1)

**Purpose:** Started directly by a user, with an optional input form.
**Category:** trigger
**Side effects:** none
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| input_schema | dict[str, Any] \\| null | no | None |  |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "input_schema": null
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| input | dict[str, Any] | no | {} |  |  |
<!-- /generated -->

## Behavior
A user starts the run directly from the UI or API. If `input_schema` is set, the UI renders a form from it and the submitted values become `input`; otherwise `input` is `{}`.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| submitted input fails `input_schema` | no | the run is rejected before it starts (SPEC-007) |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
