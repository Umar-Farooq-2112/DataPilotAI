---
status: approved
owner: core/policy
last_reviewed: 2026-11-28
purpose: Policy decisions, the write path with preview and approval, undo, and practice mode.
---
# Policy, approvals, undo and practice

## Policy engine
Every proposed action (a query, a write, a notification, an MCP tool call) is evaluated by
`PolicyRule`s in order. Each returns `allow`, `approve` (needs a human) or `block`; the strictest
result wins. If a rule cannot run, the result is `block` (fail closed). Rules in v1:

| Rule | Effect |
| --- | --- |
| `ReadOnlyByDefault` | Writes allowed only if the connection has a write login and the workflow contains a `db_write` node |
| `SqlAllowList` | Single statement; expected type only; known tables; no dangerous functions; bound parameters |
| `NoDeleteNoDdl` | `DELETE`, `TRUNCATE` and all DDL are blocked in v1 |
| `RowLimit` | Affected rows above the configured limit (default 1,000) → `approve`; above a hard cap (default 10,000) → `block` |
| `ConfirmedRules` | Each confirmed business rule is checked against the **after-state** in the write preview; a violation → `block` (or `approve` if the rule is marked soft) |
| `NodeApprovalPolicy` | The node's `approval` setting (`auto`, `always`, `auto_if_rows_under:N`) can only make the result stricter |

## Write path
1. **Validate** the SQL (parse, allow-list, bind parameters).
2. **Preview:** in a customer-database transaction, run the statement, capture affected primary keys
   with before and after values, evaluate confirmed rules on the after-state, then **roll back**.
3. **Policy:** evaluate rules on the preview. `block` → step fails with an explanation the user and any
   calling agent can read. `approve` → create an `approvals` row with the preview; the step waits.
4. **Apply** (after approval or `allow`): in a new transaction, re-run with the same parameters,
   compare the affected key set with the preview; if it differs materially, discard and re-preview
   (and re-approve if needed). Write `undo_log` rows, then commit. Idempotency: see
   [execution](execution.md).

## Undo
- Per undo entry, restore only if the row's current values equal the entry's `after` values
  (compare-and-set). Updated rows are set back to `before`; inserted rows are deleted if unchanged.
- Rows changed since the agent's write are **skipped and reported** as `conflict`; undo never
  overwrites someone else's change. A forced undo is out of scope for v1 (see ADR backlog).
- Undo goes through the same gateway, is audited, and is available from the run timeline.

## Practice mode
A practice run executes the same workflow against a **practice copy** of the database. Approvals are
auto-granted and recorded as practice; notifications are captured, not sent. The report lists every row
that would change (with before and after), every message that would be sent, the model calls and cost.
Copy strategy (SPEC-012, see ADR backlog): `CREATE DATABASE ... TEMPLATE` for local/sample setups;
`pg_dump | pg_restore` of the tables the workflow touches into a scratch database for others.
