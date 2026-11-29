---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `ai_step` (version 1), generated tables plus hand-written behavior.
---
# `ai_step` (version 1)

**Purpose:** Calls a model and validates its output against a JSON Schema.
**Category:** ai
**Side effects:** calls_model
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| task | str | yes |  | MinLen(min_length=1); MaxLen(max_length=4000) |  |
| tier | Literal[small, mid, top] | no | 'small' |  |  |
| inputs | dict[str, Annotated[str, annotation=NoneType required=True metadata=[MinLen(min_length=1), MaxLen(max_length=200), _PydanticGeneralMetadata(pattern='^[a-z][a-z0-9_]{0,39}(\\.[A-Za-z_][A-Za-z0-9_]*\|\\[[0-9]+\\])*$')]]] | no |  |  |  |
| output_schema | dict[str, Any] | no |  |  |  |
| max_output_tokens | int | no | 512 | Ge(ge=1); Le(le=4096) |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "task": "Write a short, polite follow-up message for this order",
  "tier": "small",
  "inputs": {
    "order": "each.item"
  },
  "output_schema": {
    "type": "object",
    "properties": {
      "message": {
        "type": "string"
      }
    },
    "required": [
      "message"
    ]
  }
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| output | dict[str, Any] | yes |  |  |  |
| usage | dict[str, Any] | no |  |  |  |
<!-- /generated -->

## Behavior
Calls `ctx.llm` at the requested `tier` with `task` plus the resolved `inputs`, asking for output matching `output_schema`. Invalid model output is repaired/retried by the LLM gateway (SPEC-004); `output` is only ever the schema-valid result.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| model output never matches `output_schema` after repair attempts | no | the step fails with the last validation error (SPEC-004/SPEC-007) |
| provider error/timeout | yes | gateway fallback/retry per `docs/llm/interface.md` |

## Cost
Calls a model at the configured tier (`small`/`mid`/`top`); cost is logged per `docs/llm/interface.md`'s cost ledger.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
