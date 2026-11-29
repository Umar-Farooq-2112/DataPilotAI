---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `decide` (version 1), generated tables plus hand-written behavior.
---
# `decide` (version 1)

**Purpose:** Asks structured questions about an input and gets back scored decisions.
**Category:** ai
**Side effects:** calls_model
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| input | str | yes |  | MinLen(min_length=1); MaxLen(max_length=200); pattern='^[a-z][a-z0-9_]{0,39}(\\.[A-Za-z_][A-Za-z0-9_]*\|\\[[0-9]+\\])*$' |  |
| questions | list[DecideQuestion] | yes |  | MinLen(min_length=1); MaxLen(max_length=10) |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "input": "each.item",
  "questions": [
    {
      "id": "risky",
      "prompt": "Is this order risky?",
      "kind": "boolean"
    }
  ]
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| decisions | dict[str, Decision] | yes |  |  |  |
<!-- /generated -->

## Behavior
Calls `ctx.llm` (the `decide` mode) once per `questions` entry against `input`, returning a choice/score/boolean plus a probability per question. Used for routing and risk scoring, not for free-text generation.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| provider error/timeout | yes | gateway fallback/retry per `docs/llm/interface.md` |

## Cost
Calls a model (the `decide` route); cost is logged per question.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
