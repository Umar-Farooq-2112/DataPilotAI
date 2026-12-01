---
status: approved
owner: core/practice
last_reviewed: 2026-11-30
purpose: Node doc for `_practice_prepare` (version 1), generated tables plus hand-written behavior.
---
# `_practice_prepare` (version 1)

**Purpose:** Internal: creates the practice scratch database copy.
**Category:** flow
**Side effects:** writes_database
**Policy hooks:** none; it runs before any policy-governed node and never touches the real database's write login (SPEC-012 R9).

## Config
<!-- generated:config -->
<!-- /generated -->

Example config (JSON):
```json
{
  "sql_statements": [
    "SELECT * FROM orders"
  ],
  "max_tables": 40,
  "max_rows_per_table": 50000,
  "max_rows_total": 500000,
  "large_table_policy": "fail"
}
```

## Inputs
None: it is spliced in ahead of the workflow's own start node (SPEC-012 R6), so it has no
ancestors.

## Outputs
<!-- generated:outputs -->
<!-- /generated -->

## Behavior
`POST /v1/agents/{id}/practice` (SPEC-012 R6) splices this node in ahead of the practiced
workflow's own start node, with every `db_read`/`db_write` node's SQL text collected into
`sql_statements` and the request's `limit_items`/`llm`/`large_table_policy` carried into its
config. `ctx.db.create_practice_copy` (the only call the node itself makes) selects the tables
(R3), generates scratch-database DDL (R4) and copies the data (R5) into a fresh
`dp_practice_<run_id>` database on the practice-admin server. Every later step of the run is
redirected to that scratch database instead of the real connection (R6); the destroyed copy is
dropped and the report built once the run finishes (`core/practice/hooks.py`).

Never registered as user-visible (`internal=True`): it cannot be added to a workflow by hand, and
does not appear in `GET /v1/nodes`.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| `TableLimitExceeded` (too many tables) | no | fails the run; the report is never built since no copy exists yet |
| `TableTooLarge` (per-table row limit, policy `fail`) | no | fails the run naming the table and suggesting `large_table_policy=recent` |
| `TotalRowLimitExceeded` | no | fails the run |
| practice run already at `PRACTICE_MAX_CONCURRENT` | yes | retries with backoff until a slot frees (R6) |

## Cost
No model calls.

## Example
See `docs/api/endpoints/practice.md` for the full practice-run flow.
