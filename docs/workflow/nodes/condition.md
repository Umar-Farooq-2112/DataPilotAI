---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `condition` (version 1), generated tables plus hand-written behavior.
---
# `condition` (version 1)

**Purpose:** Evaluates a boolean expression and branches true/false.
**Category:** flow
**Side effects:** none
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| expr | str | yes |  | MinLen(min_length=1); MaxLen(max_length=500) |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "expr": "find.row_count > 0"
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| branch | Literal[true, false] | yes |  |  |  |
<!-- /generated -->

## Behavior
Evaluates `expr` (R5) against the paths in scope and takes the `true` or `false` outgoing edge. Evaluation is pure and local to the engine process: no database or model call, no side effects, and the same input always takes the same branch.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| `expr` raises at evaluation time (e.g. division by zero, an unresolved path) | no | caught; mostly prevented by validation (R5/R6), but data-dependent errors (a null field) surface at run time (SPEC-007) |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
