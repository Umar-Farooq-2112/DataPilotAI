---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `db_write` (version 1), generated tables plus hand-written behavior.
---
# `db_write` (version 1)

**Purpose:** Runs a single UPDATE or INSERT against the connected database.
**Category:** data
**Side effects:** writes_database
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| sql | str | yes |  | MinLen(min_length=1) |  |
| params | dict[str, Any] | no |  |  |  |
| expected_max_rows | int \\| null | no | None | Ge(ge=1); Le(le=10000) |  |
| approval | str | no | 'always' | pattern='^(auto\|always\|auto_if_rows_under:\\d+)$' |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "sql": "UPDATE orders SET status = 'followed_up' WHERE order_id = :order_id",
  "params": {
    "order_id": {
      "path": "each.item.order_id"
    }
  },
  "approval": "auto_if_rows_under:100"
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| affected_rows | int | yes |  |  |  |
| undo_ref | str \\| null | no | None |  |  |
<!-- /generated -->

## Behavior
Runs `sql` (`UPDATE` or `INSERT` only) with bound `params`. The policy engine (SPEC-009) decides whether the write needs approval, using `approval` as a hint only: `auto` lets a confirmed-safe write through, `always` forces approval, `auto_if_rows_under:N` auto-approves when the gateway's write preview affects fewer than `N` rows. Every apply is idempotent (`ctx.side_effect`) and writes an undo-log entry (`undo_ref`) in the same transaction.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| `sql_rejected` | no | caught at validation time (R4) |
| write preview exceeds `expected_max_rows` | no | blocked, reported to the approver (SPEC-009) |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
