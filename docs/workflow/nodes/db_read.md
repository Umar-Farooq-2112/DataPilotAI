---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `db_read` (version 1), generated tables plus hand-written behavior.
---
# `db_read` (version 1)

**Purpose:** Runs a single SELECT against the connected database.
**Category:** data
**Side effects:** reads_database
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| sql | str | yes |  | MinLen(min_length=1); MaxLen(max_length=20000) |  |
| params | dict[str, Any] | no |  |  |  |
| max_rows | int | no | 500 | Ge(ge=1); Le(le=10000) |  |
| timeout_s | int | no | 30 | Ge(ge=1); Le(le=120) |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "sql": "SELECT order_id, customer_id FROM orders WHERE status = 'pending' AND created_at < now() - interval '7 days'",
  "max_rows": 500
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| rows | list[dict[str, Any]] | yes |  |  |  |
| row_count | int | yes |  |  |  |
| truncated | bool | yes |  |  |  |
<!-- /generated -->

## Behavior
Runs `sql` with `params` bound (never spliced into the SQL text) through the DB gateway's read path, capped at `max_rows` and `timeout_s`. `truncated` is `true` when more rows matched than `max_rows` returned. Never writes; always safe to retry.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| `sql_rejected` | no | caught at validation time (R4); not a runtime retry |
| query exceeds `timeout_s` | yes | the engine retries with backoff (SPEC-007) |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
