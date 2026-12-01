---
status: approved
owner: core/policy
last_reviewed: 2026-11-30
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
   calling agent can read. `approve` → create an `approvals` row with the preview; the step waits
   (`expires_at`, default `APPROVAL_DEFAULT_TIMEOUT` 7 days or the node's own `timeout`; ADR-009
   decides what happens if nobody answers in time, and SPEC-007 R9's generic step-suspend
   timeout is what actually wakes the step back up).
4. **Apply** (after approval or `allow`): inside `ctx.side_effect` (R7 below), in a new
   transaction, re-run with the same parameters, compare the affected key set with the preview;
   if it differs materially, discard and re-preview (and re-approve if needed, superseding the
   stale approval). Before committing, write `undo_log` rows and record the customer
   transaction's `xid8` on the platform `side_effects` row, then commit. Idempotency: see
   [execution](execution.md).

### Exactly-once across crashes (ADR-011)
A customer-database write cannot use SPEC-007's marker-row trick directly (marker and effect live
in different databases), so the write path reads `pg_current_xact_id()` inside its own
transaction and, before committing, updates the platform `side_effects` row to
`{phase: "committing", xid8, connection_id}` in its own immediately-committed transaction — the
same two-step shape as SPEC-007's `started`/`done` markers, just with an extra fact (`xid8`)
recorded in between. If a retry finds that row still in this state, it asks the customer database
directly: `SELECT pg_xact_status(:xid8)`.
- `committed` -> the write already happened; keep the `undo_log` rows, mark the side effect
  `done`, **never** re-run the statement.
- `aborted` -> it never happened; delete the pending `undo_log` rows and re-run from preview
  (R3), never reusing the old approval unless its `key_set_hash` still matches.
- `in progress` -> wait up to 10s and ask again, then treat it as unknown.
- `NULL` (the server no longer remembers the transaction) or still unresolved after the wait ->
  **`Unknown`**: fail the step with `side_effect_unknown` and surface an in-app-visible failure.
  The write is never repeated automatically. A `started` row with no `committing` phase recorded
  died before step 4 and is safe to restart from preview.
This needs PostgreSQL 13+ (`pg_xact_status`/`xid8`); older servers fail the connection test and
`preview_write`/`apply_write` with `write_support`.

## Undo
- Per undo entry, restore only if the row's current values equal the entry's `after` values
  (compare-and-set). Updated rows are set back to `before`; inserted rows are deleted if unchanged
  (ADR-008).
- Rows changed since the agent's write are **skipped and reported** as `conflict`; undo never
  overwrites someone else's change. A forced undo is out of scope for v1.
- An insert's undo needs the write login's `DELETE` privilege on that table; without it, each
  entry becomes `conflict` with detail `no_delete_privilege`. The platform itself never issues
  `DELETE` for agent-authored SQL (only undo ever does).
- Undo goes through the same gateway, is audited, and is available from the run timeline
  (`GET`/`POST /v1/steps/{id}/undo`).

## Practice mode
A practice run (`runs.mode = 'practice'`) executes the same workflow against a **scratch copy** of
the database on a platform-controlled server (ADR-007), never the customer's own. The engine
splices an internal `_practice_prepare` step (SPEC-012 R6) ahead of the workflow's own start node;
it selects the tables the workflow's `db_read`/`db_write` SQL needs (closure over foreign keys and
confirmed rules, capped at `PRACTICE_MAX_TABLES`), generates scratch-database DDL from the latest
schema snapshot, and copies the data with `COPY` (read login only, bounded by
`PRACTICE_MAX_ROWS_PER_TABLE`/`PRACTICE_MAX_ROWS_TOTAL`). Every later step of the run is
transparently redirected to that scratch database (`core/engine/dbcontext.py`'s
`practice_connector`), with no change to `db_read`/`db_write`'s own node code.

Within that run:
- **Approvals** (both the `approval` node and a `db_write` that would need one) are auto-granted:
  an `approvals` row is still written, `status='approved'`, `decided_by='system:practice'`, so the
  report can say "this would have required approval" (R7) without ever suspending for a human.
- **`notify`** never sends: it renders the same template and returns `delivery_status: "captured"`
  with the rendered title/message and recipients, for the report's "Messages" section; no
  `notifications` row is written.
- **`limit_items`** caps every `for_each` to the first N items; the `for_each` step's own output
  records the full item count so the report can show both the observed count and an estimate
  scaled to it (`limited_items` warning).
- **`llm: "fake"`** routes every `ai_step`/`decide` tier to the `fake` provider (schema-valid
  placeholder output, zero cost); `llm: "real"` uses the configured routes and records real cost.

The report (`practice_reports`, one row per run, survives the scratch copy's deletion) lists every
row that would change (before/after, from the same `undo_log` the write path already writes),
every captured message, the model calls and cost, which approvals would have been required, and
warnings (`subset_data`, `type_downgraded`, `not_copied`, `limited_items`). The scratch database is
dropped once the run reaches a terminal status (succeeded, failed or cancelled); a reaper sweeps
anything a crash left behind, keyed off the deterministic `dp_practice_<run_id>` name
(`PRACTICE_COPY_TTL_HOURS`). See `docs/adr/ADR-007-practice-copy-strategy.md` and
`docs/api/endpoints/practice.md`.
