---
status: approved
owner: core/blocks
last_reviewed: 2026-11-30
purpose: Node doc for `db_write` (version 1), generated tables plus hand-written behavior.
---
# `db_write` (version 1)

**Purpose:** Runs a single UPDATE or INSERT against the connected database.
**Category:** data
**Side effects:** writes_database
**Policy hooks:** validate (R1) -> preview + confirmed-rule checks (R3/R4) -> policy (R2) ->
block / auto-apply / approval (R5) -> apply (R6/R7), per `docs/engine/policy-approvals-undo.md`
(SPEC-009).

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
Runs `sql` (`UPDATE` or `INSERT` only, never `DELETE`/DDL) with bound `params`, resolved the same
way as `db_read`'s. `ctx.db.propose_write` validates it, runs it inside a rolled-back preview
transaction (capturing before/after images per row and the affected key-set hash), checks every
confirmed business rule that touches the write's table, and runs the policy engine; `approval`
is one input among several (`RowLimit`, `ConfirmedRules`, `NodeApprovalPolicy` can all still force
or relax approval — see `docs/engine/policy-approvals-undo.md`). `auto` lets a confirmed-safe,
small write through; `always` forces approval; `auto_if_rows_under:N` needs approval once the
preview's affected rows reach `N`. A write needing approval creates an `approvals` row (with the
full preview) and suspends the step (`waiting_approval`) without holding a worker; the resumed
step applies after `approve`, fails with `approval_rejected` after `reject`, or
`approval_expired` if nobody decided in time. Apply is exactly-once (`ctx.side_effect`, crash-safe
via `pg_xact_status`, ADR-011) and writes one `undo_log` entry per affected row before committing;
`undo_ref` is the step id, used by `GET`/`POST /v1/steps/{id}/undo`. If the affected rows changed
between preview and apply, the write is rolled back, re-previewed and re-evaluated — allowed
proceeds with a fresh attempt, anything stricter supersedes the old approval with a new one.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| `policy_blocked` | no | the write (or a confirmed-rule violation) was blocked; the reasons are in the error message |
| `approval_rejected` | no | a human rejected the approval |
| `approval_expired` | no | nobody decided before the approval's timeout |
| `write_support` | no | the customer database is older than PostgreSQL 13 (ADR-011) |
| `side_effect_unknown` | no | crash reconciliation could not determine whether the write committed; it is never retried automatically |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
