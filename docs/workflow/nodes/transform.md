---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `transform` (version 1), generated tables plus hand-written behavior.
---
# `transform` (version 1)

**Purpose:** Reshapes a list of rows with declarative operations (no side effects).
**Category:** data
**Side effects:** none
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| source | str | yes |  | MinLen(min_length=1); MaxLen(max_length=200); pattern='^[a-z][a-z0-9_]{0,39}(\\.[A-Za-z_][A-Za-z0-9_]*\|\\[[0-9]+\\])*$' |  |
| operations | list[Annotated[SelectOp \\| RenameOp \\| FilterOp \\| MapOp \\| CountOp \\| SumOp \\| GroupByOp, annotation=NoneType required=True discriminator='op']] | yes |  | MinLen(min_length=1); MaxLen(max_length=20) |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "source": "find.rows",
  "operations": [
    {
      "op": "select",
      "fields": [
        "order_id",
        "customer_id"
      ]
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
| result | Any | no | None |  |  |
<!-- /generated -->

## Behavior
Applies `operations` in order to the list at `source`, purely in the engine process (no database or model call): `select`/`rename` reshape fields, `filter`/`map` evaluate the expression language (R5) per row, `count`/`sum`/`group_by` aggregate. `result` is whatever the last operation produces (a list, a number, or a list of groups).

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| an operation's `expr` fails to evaluate on a row | no | the step fails (SPEC-007) |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
