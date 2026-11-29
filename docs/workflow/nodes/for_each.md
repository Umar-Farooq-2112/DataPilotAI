---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `for_each` (version 1), generated tables plus hand-written behavior.
---
# `for_each` (version 1)

**Purpose:** Runs the per-item chain once per item, then the after-loop chain once.
**Category:** flow
**Side effects:** none
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| items | str | yes |  | MinLen(min_length=1); MaxLen(max_length=200); pattern='^[a-z][a-z0-9_]{0,39}(\\.[A-Za-z_][A-Za-z0-9_]*\|\\[[0-9]+\\])*$' |  |
| max_items | int | no | 100 | Ge(ge=1); Le(le=1000) |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "items": "find.rows",
  "max_items": 500
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| results | list[Any] | no |  |  |  |
<!-- /generated -->

## Behavior
Iterates the list at `items` (capped at `max_items`), running the `each`-branch chain once per item with `item`/`index` in scope, then the `done`-branch chain once with `results` (the list of each iteration's final output) available. Checkpointed per iteration (SPEC-007) so a crash resumes mid-loop instead of restarting it.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| `items` resolves to more than `max_items` entries | no | truncated to `max_items`, logged (SPEC-007) |
| an iteration's chain fails | depends | the loop stops or continues per the engine's retry policy (SPEC-007) |

## Cost
No model calls directly; the per-item chain's own nodes may.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
