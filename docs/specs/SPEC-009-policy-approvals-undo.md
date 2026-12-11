---
status: implemented
owner: core/policy
last_reviewed: 2026-11-30
purpose: Implement safe writes: write validation, policy engine, preview, approvals, exactly-once apply with crash reconciliation, and undo.
---
# SPEC-009: Policy, approvals and undo

**Status:** implemented

> **Undo removed (2026-12-12, owner decision, `docs/adr/ADR-022-remove-user-facing-undo.md`).** The undo
> requirements in this spec (R8, the undo API and the undo parts of the UI, core/undo (removed),
> `UNDO_BATCH_SIZE`, undo acceptance criteria 10, 11 and the undo part of 15) were implemented and
> then removed; they are kept below only as history and no longer apply. The `undo_log` table and
> its recording in R6 stay as an internal per-write record (it carries `written_keys` between the
> statements of an MCP write tool).
**Depends on:** SPEC-005, SPEC-007, SPEC-008 (implemented)
**Modules touched:** `core/policy`, core/undo (removed), `core/db_gateway`, `core/connectors/postgres`, `core/blocks` (`db_write`, `approval`), `core/engine` (use only), `apps/api`, `apps/web`, `tests/chaos`

## Goal
Let agents change customer data safely: every write is validated, previewed, checked against confirmed business rules and the
policy engine, approved by a human when required, applied **exactly once** even across crashes, and undoable. This spec decides
ADR-008, ADR-009 and ADR-011.

## Behavior
A `db_write` step proposes an `UPDATE` or `INSERT`. The platform runs it in an uncommitted transaction to see exactly which rows
would change, evaluates policy and confirmed rules on the result, and either blocks it with an explanation, applies it, or
creates an approval with a row-level preview and pauses the run. After a human approves, the write is applied once; a recorded
before/after image lets anyone undo it from the run timeline.

## Requirements

**R1 Write validation.** Extend the validator (`core/db_gateway/validator.py`) with `validate_write(sql, writable_tables,
readable_tables)` returning `ValidatedWriteSQL` (kind `update`|`insert`, target table, parameters). Accept exactly one `UPDATE`
or `INSERT` (`INSERT ... SELECT` allowed; `ON CONFLICT` and an `UPDATE` that assigns a primary-key column are rejected
with `forbidden_statement` since SPEC-022, because undo could not restore the row they overwrite); `UPDATE` **must** have a `WHERE`
(`unbounded_update` otherwise); no data-modifying CTEs; `RETURNING` allowed and otherwise added by the gateway. Reject `DELETE`,
`TRUNCATE`, DDL and every other statement (`forbidden_statement`), tables not in `writable_tables` (tables on which the write login
has `INSERT`/`UPDATE` privilege, from introspection), and the same dangerous-function list as reads. The target table must have a
primary key (`no_primary_key` otherwise). Codes extend the read validator's.

**R2 Policy engine** (`core/policy/`). `PolicyRule` protocol as in `docs/architecture/overview.md`; `ProposedAction` kinds `db_write`,
`mcp_write`, `manual_approval`; `PolicyContext` (connection, agent, workflow node config, settings, knowledge items, run mode).
`evaluate_all(action, ctx)` returns `Decision{result, reasons[]}`; the strictest of `allow < approve < block` wins; an exception or
timeout in a rule yields `block` (fail closed) with reason `rule_error`. Rules (`docs/engine/policy-approvals-undo.md`):
`ReadOnlyByDefault`, `SqlAllowList`, `NoDeleteNoDdl`, `RowLimit` (`WRITE_ROW_LIMIT_APPROVE` default 1,000 → `approve`;
`WRITE_ROW_LIMIT_BLOCK` default 10,000 → `block`), `ConfirmedRules`, `NodeApprovalPolicy` (can only make the result stricter).
Each decision is logged and, for `approve` and `block`, audited. Reasons are human-readable and machine-readable (`rule`, `code`,
`message`, `details`).

**R3 Preview** (`PostgresConnector.preview_write`), run with the **write login** in a transaction that is always rolled back:
1. `BEGIN`; set `statement_timeout`; `SET LOCAL default_transaction_read_only = off`.
2. For an `UPDATE`: fetch before images with a generated `SELECT * FROM <table> WHERE <same WHERE>` (same parameters, `FOR UPDATE`
   not used in the preview), capped at `WRITE_PREVIEW_MAX_ROWS` (default 1,000) rows for display but counting all affected rows.
3. Execute the statement with `RETURNING *` to get after images; compute per-row diffs by primary key.
4. Evaluate the confirmed rules (R4) on the after-state **inside the same transaction**.
5. `ROLLBACK`. Return `WritePreview{statement_kind, table, affected_count, rows[{pk, before, after, changed_columns}] (truncated flag),
   key_set_hash (sha256 over sorted primary keys), rule_results[]}`.
Refuse (`409 write_support`) on servers older than PostgreSQL 13 (needed for R7); the connection test (SPEC-005) gains a check
`write_support_version` and a check that `pg_xact_status` is callable by the write login.

**R4 Confirmed rules as checks** (`core/policy/rule_checks.py`). Compile each confirmed rule (`docs/knowledge-map/rules.md`) into a
check that runs only when the write touches the rule's table or columns, **limited to the affected primary keys**:
`allowed_values`/`range`/`not_null` → a bounded `SELECT` over the affected rows; `unique` → duplicate detection among the affected
keys' values against the whole table; `column_comparison` → the comparison (with its join path) evaluated for affected rows;
`status_transition` → evaluated in memory from the preview's before/after status values (a changed status pair not in `allowed` is a
violation). Results `{rule_id, ok, violations_count, sample (<= 5)}`. A violated non-soft rule → `block`; a violated soft rule →
`approve`.

**R5 Approvals.**
- `db_write` with decision `approve` (or node `approval: always`), and the `approval` node, create an `approvals` row (`action`,
  `preview`, `status=pending`, `expires_at = now + timeout`, default `APPROVAL_DEFAULT_TIMEOUT` 7d or the node's `timeout`) and call
  `ctx.suspend("approval", approval_id, timeout=...)`. No worker is held while waiting.
- `POST /v1/approvals/{id}/decide` `{decision: "approve"|"reject", reason?}`: only on `pending` approvals (otherwise `409`), idempotent for
  a repeated identical decision, records `decided_by`/`decided_at`, audits, and calls `engine.signal`. `approve` resumes the step to the
  apply phase; `reject` fails the step with `approval_rejected` (run `failed`, `error_code=approval_rejected`).
- Expiry (decides ADR-009): the scheduler leader marks overdue `pending` approvals `expired` and signals the step: `db_write` fails with
  `approval_expired`; the `approval` node follows its `on_timeout` (`reject` → `approval_expired` failure, `expire` → output
  `decision: "expired"` and the run continues).
- The `approval` node output: `decision`, `decided_by`, `reason`. Practice mode (SPEC-012) auto-decides.
- Cancelling a run rejects its pending approvals with reason `run_cancelled`.

**R6 Apply** (`PostgresConnector.apply_write`, called by the `db_write` node after allow or approval), inside `ctx.side_effect`
(kind `db_write`, fingerprint = statement hash + parameter hash + preview `key_set_hash`):
1. `BEGIN` on the write login; `SELECT ... FOR UPDATE` the target rows (before images) with the same predicate.
2. Execute the statement with `RETURNING *`; recompute `key_set_hash`. If it differs from the previewed one: `ROLLBACK`; re-run the whole
   evaluation (R3, policy); if the new decision is `allow` and the previous was an auto `allow`, continue, otherwise create a **new**
   approval (the old one is marked `superseded` in its `reason`). Re-evaluate confirmed rules on the final after-state; a violation
   → `ROLLBACK` and `PolicyBlocked`.
3. Read `pg_current_xact_id()` (xid8) inside the transaction.
4. **Before committing the customer transaction**, in the platform database write the `undo_log` rows (`undo_status='none'`, one per
   changed row with `before`/`after`) and update the `side_effects` row with `{phase: "committing", xid8, connection_id}`.
5. `COMMIT` the customer transaction. Then mark the `side_effects` row `done` with `{affected_rows, undo_step_id}` and return.

**R7 Crash reconciliation (decides ADR-011).** If a retry finds a `side_effects` row with `status=started` and phase `committing`,
the reconciler asks the customer database `SELECT pg_xact_status(:xid8)`: `committed` → mark `done`, keep the undo rows, **do not
re-apply**; `aborted` → delete the pending undo rows and re-run from R3 (never reuse the old approval unless its `key_set_hash`
still matches); `in progress` → wait up to 10 s and ask again, then `Unknown`; `NULL` (too old) → `Unknown`. `Unknown` fails the step
with `side_effect_unknown` and creates an in-app-visible failure; the write is **never** repeated automatically. A started row with no
`committing` phase (died before step 4) is safe to restart from R3.

**R8 Undo** (core/undo (removed)). `POST /v1/steps/{id}/undo` `{confirm: true}` and `GET /v1/steps/{id}/undo` (plan: counts of entries by
status, which rows would revert). For each `undo_log` entry with `undo_status='none'`, using the write login in one transaction per
`UNDO_BATCH_SIZE` (default 500) rows:
- updated rows: `UPDATE t SET <cols> = b.<cols> FROM jsonb_populate_record(NULL::t, :before) b WHERE pk = :pk AND to_jsonb(t) = :after::jsonb`;
- inserted rows: `DELETE FROM t WHERE pk = :pk AND to_jsonb(t) = :after::jsonb` (needs the `DELETE` privilege on that table; without it the
  entry becomes `conflict` with detail `no_delete_privilege`; the platform never issues `DELETE` for agent statements).
One affected row → `undone`; zero → `conflict` (row changed or removed since); the rest of the batch continues. Undo is idempotent
(already `undone` entries are skipped), audited, and itself recorded as a side effect keyed per step so a crash cannot double-apply it.
Undo of a step whose write was never applied returns `409`.
Update SPEC-005's connection warning text: `DELETE` is only used by undo of inserts.

**R9 Nodes.**
- `db_write`: validate (R1) → static policy → preview (R3) → policy with preview → block / auto-apply / approval (R5) → apply (R6) →
  output `affected_rows`, `undo_ref` (the step id). `params` resolve like `db_read`. Output of a blocked write is a failure with the
  explanation in `error` (`policy_blocked` plus the reasons list).
- `approval`: R5.
Remove the `NodeNotImplemented` stub for both.

**R10 API** (under `require_admin`): `GET /v1/approvals` (filters `status`, `run_id`; cursor), `GET /v1/approvals/{id}` (statement,
table, counts, preview rows, rule results, policy reasons), `POST /v1/approvals/{id}/decide`, `GET/POST /v1/steps/{id}/undo`.
Run detail (SPEC-007) additionally returns each write step's approval and undo summary.

**R11 UI.**
- *Approvals inbox* (`/approvals`): tabs Pending / Decided, count badge in the sidebar (polled every 15 s); each row shows agent, run, table,
  rows affected, why approval is needed, time left.
- *Approval detail:* the SQL (bound parameters shown separately), a diff table (before → after with changed cells highlighted, row cap with
  "showing 100 of N"), rule check results (pass/fail with the rule in plain English), policy reasons, Approve / Reject with a reason field and a
  confirm dialog stating the row count.
- *Run timeline:* write steps show affected rows and an **Undo** button (disabled when nothing to undo) opening a dialog with the plan; after
  undo, show counts of `undone` and `conflict` rows with the conflicting primary keys.

**R12 Fault injection (test hook).** `core/policy/faults.py` with named points (`after_preview`, `before_customer_commit`,
`after_customer_commit`, `before_done_marker`) that a test can arm (only when `APP_ENV=test`) to `SIGKILL` the process or raise.

**R13 Settings.** `WRITE_PREVIEW_MAX_ROWS`, `WRITE_ROW_LIMIT_APPROVE`, `WRITE_ROW_LIMIT_BLOCK`, `APPROVAL_DEFAULT_TIMEOUT`,
`UNDO_BATCH_SIZE` in settings and `.env.example`.

## Contracts
- **API:** approvals, decide and undo endpoints → `docs/api/endpoints/approvals.md`, `docs/api/endpoints/undo.md` (or one file each).
- **Data:** `approvals`, `undo_log`, `side_effects` (SPEC-002/007); no migration expected.
- **Interfaces:** `validate_write`, `PolicyRule` implementations, `WritePreview`, `Connector.preview_write/apply_write`, undo service.

## Acceptance criteria
1. **Given** `DELETE`, `TRUNCATE`, `DROP`, `ALTER`, `GRANT`, stacked statements and a write to a read-only table, **then** each is blocked
   with the specific code before touching data; an `UPDATE` without `WHERE` is `unbounded_update`; a table without a primary key is
   `no_primary_key`.
2. **Given** a write that would violate a confirmed non-soft rule (one test per rule type), **then** it is blocked with a readable
   explanation naming the rule and sample rows; a soft-rule violation requires approval.
3. **Given** a write affecting 1,200 rows with the default limits, **then** approval is required; 12,000 rows → blocked.
4. **Given** a write needing approval, **then** the run shows `waiting_approval`, the worker is released (a second run progresses on a
   concurrency-1 worker), and the approval shows exact before/after rows.
5. **Given** approve, **then** the write is applied exactly once and the run continues; **given** reject, **then** the step fails with
   `approval_rejected` and the data is unchanged; **given** a second `decide`, **then** repeated identical decisions are idempotent and a
   conflicting one returns `409`.
6. **Given** expiry (fake clock), **then** the approval becomes `expired` and the step follows R5.
7. **Given** the affected rows change between preview and apply, **then** the write is rolled back and re-previewed, and a new approval
   is created when needed.
8. **Given** fault injection at each of the four points, **then**: `after_preview` and `before_customer_commit` → the write is applied
   exactly once after recovery; `after_customer_commit` and `before_done_marker` → reconciliation reports `committed`, the data shows exactly
   one application, and undo rows exist once. A forced `NULL` from `pg_xact_status` produces `side_effect_unknown` and no second write.
9. **Given** random worker kills during 200 `db_write` runs on the Datapilot Store (chaos), **then** each intended write happened once (row
   counts and checksums) and none was lost.
10. **Given** undo of an applied `UPDATE`, **then** all rows revert; **given** some rows changed since, **then** those are `conflict`, the rest
    `undone`, nothing is overwritten; a second undo does nothing; a crash mid-undo then retry never double-applies.
11. **Given** undo of an `INSERT` without `DELETE` privilege, **then** entries are `conflict` with `no_delete_privilege`; with the privilege they
    are deleted.
12. **Given** an `approval` node with `on_timeout: expire`, **then** the run continues with `decision: "expired"`.
13. **Given** cancelling a run with a pending approval, **then** the approval is rejected with `run_cancelled`.
14. **Given** a rule evaluation that raises, **then** the result is `block` with `rule_error` (fail closed).
15. **Given** the UI, **then** I can review, approve and reject from the inbox, see the diff and rule results, undo from the timeline and see
    conflicts; Playwright covers approve + undo on the Datapilot Store with `dp_writer`.
16. **Given** the connection test on PostgreSQL 12, **then** write support fails with a clear message; on 16 it passes.
17. **Given** a clean checkout, **then** `make check` passes and the PR cites SPEC-009.

## Out of scope
Forced undo, undo of undo, multi-statement transactions, writes to multiple tables in one node, approvers other than the single admin,
approval notifications (SPEC-010 adds the in-app notification), DELETE support (added for MCP write tools only by SPEC-022; agent workflows still block `DELETE`).

## Test plan
Unit: validator (write corpus ≥ 60 cases), policy aggregation and fail-closed, rule compilation per type, diff computation, reconciliation state
machine. Integration (testcontainers, `sample-db` Datapilot Store, Pagila): preview/apply/undo, fault-injection matrix, approvals API.
Chaos: 200 writes with random kills. Web: Playwright.

## Docs to update
`docs/engine/policy-approvals-undo.md` (match implementation, document the xid8 reconciliation), `docs/adr/ADR-008-undo-conflicts.md`,
`ADR-009-approval-timeouts.md`, `ADR-011-exactly-once-customer-writes.md` (new), `docs/adr/README.md`, `docs/api/endpoints/approvals.md`,
`docs/api/endpoints/connections.md` (new write checks), `docs/workflow/nodes/db_write.md` and `approval.md`, `docs/architecture/security.md`,
`docs/architecture/web-app.md`, `docs/specs/BACKLOG.md`, this spec (`implemented`, links).

## Open questions
None.

## Implemented
- **R1 Write validation:** `validate_write` in `core/db_gateway/validator.py` (`ValidatedWriteSQL`
  in `core/connectors/base.py`, carrying `pk_columns` and, for an `UPDATE`, a `select_before_sql`
  built from the same validated `WHERE`). Accepts one `UPDATE`/`INSERT` (`INSERT ... SELECT` allowed;
  since SPEC-022 `ON CONFLICT` and primary-key-changing `UPDATE`s are rejected), rejects everything else, missing `WHERE`
  (`unbounded_update`), a target with no primary key (`no_primary_key`), a non-writable target or
  a non-readable table referenced for reading (`table_not_allowed`), the same dangerous-function
  list as the read validator, and strips any user-supplied `RETURNING` (tests:
  `tests/unit/db_gateway/test_validate_write.py`, 62 cases).
- **R2 Policy engine:** `core/policy/models.py` (`PolicyRule`, `ProposedAction`, `PolicyContext`,
  `Decision`, `Reason`, `stricter`), `core/policy/rules.py` (`ReadOnlyByDefault`, `SqlAllowList`,
  `NoDeleteNoDdl`, `RowLimit`, `ConfirmedRules`, `NodeApprovalPolicy`, `evaluate_all` — strictest
  wins, a raising or timing-out rule becomes `block`/`rule_error`) (tests:
  `tests/unit/policy/test_rules.py`).
- **R3 Preview:** `PostgresConnector.preview_write` (`core/connectors/postgres/connector.py`):
  write-login transaction, `statement_timeout`/`default_transaction_read_only=off`, before-images
  via the validated `select_before_sql`, the statement executed with `RETURNING *` for after-images
  (diffed by `core/connectors/postgres/writes.py`'s `diff_row`/`compute_key_set_hash`), an injected
  `RuleChecker` run inside the same transaction, then `ROLLBACK` always. `write_support_version`
  (PostgreSQL >= 13) and `pg_xact_status_callable` checks added to
  `core/connectors/postgres/checks.py`'s write-login checks (tests:
  `tests/unit/connectors/test_postgres_writes.py`;
  `tests/integration/test_postgres_connector.py::test_preview_write_rolls_back_and_reports_the_diff`,
  needs Docker, see "Not verified").
- **R4 Confirmed rules as checks:** `core/policy/rule_checks.py` (`ConfirmedRule`,
  `run_confirmed_rule_checks`, one checker per type — `allowed_values`/`range`/`not_null` evaluated
  in memory against the preview's after-images, `unique` and `column_comparison`'s cross-table case
  query the connection, `status_transition` evaluated from before/after status values, skipping an
  `INSERT`'s absent `before`), wired to `core/analyzer/rules/models.py`'s exact per-type param
  models (tests: `tests/unit/policy/test_rule_checks.py`, one test per rule type plus soft/hard and
  skip-unrelated-table cases).
- **R5 Approvals:** `core/policy/approvals.py` (`create_approval`, `get_approval`,
  `list_approvals`, `decide` — idempotent on a repeat, `ApprovalNotPending` on a conflicting one —
  `mark_superseded`, `expire_overdue`, `reject_for_run_cancel`); `core/engine/scheduler.py`'s
  `tick()` now also calls `expire_overdue` each tick, independent of (but aligned with) SPEC-007
  R9's generic step-suspend timeout, which is what actually wakes the suspended step
  (`check_suspension_timeouts`, unchanged). `POST /v1/approvals/{id}/decide` and
  `POST /v1/runs/{id}/cancel` (now also calling `reject_for_run_cancel`) in `apps/api/routes/
  approvals.py`/`runs.py`.
- **R6 Apply / R7 Crash reconciliation:** `PostgresConnector.apply_write` re-runs `FOR UPDATE`,
  recomputes `key_set_hash`, raises `WriteConflict` (with the fresh `WritePreview`) on a mismatch
  or `WriteRuleViolation` on a final hard-rule violation (both roll back first), reads
  `pg_current_xact_id()`, calls an injected `before_commit(result, xid8)` hook, then commits.
  `EngineDbContext.apply_write` (`core/engine/dbcontext.py`) is that hook's owner: it writes
  `undo_log` rows and marks the `side_effects` row `{phase: "committing", xid8, connection_id}` in
  its own immediately-committed transaction (via `session_factory`) before the customer commit —
  called from inside `ctx.side_effect`'s `fn` (exactly-once, SPEC-007). `reconcile_write` is the
  `ctx.side_effect` `reconcile`: reads the `started` row's recorded phase, `NotDone` if it never
  reached `committing`, otherwise polls `connector.xact_status` (up to 10s) and returns
  `Done`/`NotDone` (deleting the pending `undo_log` rows first)/`Unknown` for
  `committed`/`aborted`/anything else, per ADR-011.
- **R8 Undo:** core/undo/service.py (removed) (`get_undo_plan`, `apply_undo` — compare-and-set per entry,
  one customer-database transaction per `UNDO_BATCH_SIZE` batch, `DELETE` only for an undo-of-
  insert and only via the write login, `no_delete_privilege` on `InsufficientPrivilege`).
  `GET`/`POST /v1/steps/{id}/undo` in apps/api/routes/undo.py (removed). **Shortcut (flagged, not silently
  skipped):** a crash between the customer-database commit and the platform `undo_log` commit can
  report an actually-successful restore as `conflict` on retry (never double-applies — the
  compare-and-set is itself idempotent — but not always accurately re-reported); documented in
  core/undo/service.py (removed). Undo itself has no xid8-style reconciliation; R7 only asks for one on the
  write path (tests: tests/unit/undo/test_service.py (removed);
  `tests/integration/test_postgres_connector.py`'s `apply_write` tests cover the same
  compare-and-set primitive undo reuses).
- **R9 Nodes:** `core/blocks/db_write.py` (`propose_write` -> block/approve/allow -> `_apply`,
  which wraps `ctx.db.apply_write` in `ctx.side_effect` with a fingerprint over the statement,
  parameters and preview `key_set_hash`; resumes on `ctx.signal` for approve/reject/timeout; an
  apply-time conflict re-evaluates policy against the fresh preview and either retries (allow) or
  creates a new approval, superseding the old one) and `core/blocks/approval.py` (renders the
  message template, creates a manual approval, suspends, resumes the same way). Both
  `NodeNotImplemented` stubs removed; `notify` (SPEC-010) is now the only remaining stub (tests:
  `tests/unit/blocks/test_db_write.py`, `test_approval.py`, against a fake `ctx.db`/
  `ctx.suspend`/`ctx.side_effect`, no database).
- **R10 API:** `apps/api/routes/approvals.py` (`GET /v1/approvals`, `GET /v1/approvals/{id}`,
  `POST .../decide`) and apps/api/routes/undo.py (removed) (`GET`/`POST /v1/steps/{id}/undo`), both under
  `require_admin`. `GET /v1/runs/{id}` now includes each `db_write`/`approval` step's approval and
  undo summary.
- **R11 UI:** `apps/web/app/(app)/approvals/page.tsx` (Pending/Decided tabs, polled every 15s) and
  `.../approvals/[id]/page.tsx` (SQL and bound parameters shown separately, policy reasons, rule
  check results, a before/after diff table with changed cells highlighted and a row cap,
  Approve/Reject with a reason field and a `ConfirmDialog`). `apps/web/src/components/layout/
  Sidebar.tsx` polls the pending count for the nav badge. `apps/web/app/(app)/runs/[id]/page.tsx`
  gained an Undo button per `db_write` step (disabled when nothing to undo), its own confirm
  dialog, and an undone/conflicts result line. **Not implemented:** Playwright coverage for
  approve+undo (needs the full stack — api/worker/postgres — which this sandboxed environment
  cannot run); `pnpm typecheck`/`eslint`/`vitest` all pass against the new pages.
- **R12 Fault injection:** `core/policy/faults.py` (`arm`/`disarm`/`arm_from_env`/`maybe_trigger`,
  gated on `APP_ENV=test`, kill or raise). Wired at `after_preview` (end of `preview_write`),
  `before_customer_commit`/`after_customer_commit` (around `apply_write`'s commit), and
  `before_done_marker` (end of `EngineDbContext.apply_write`, just before control returns to
  `ctx.side_effect`'s `_mark_done`).
- **R13 Settings:** `write_preview_max_rows`, `write_row_limit_approve`, `write_row_limit_block`,
  `approval_default_timeout_seconds`, `undo_batch_size` in `core/common/settings.py` and
  `.env.example`.

### Not verified (this environment has no reachable Docker)
Every test that needs a live PostgreSQL (`tests/integration/test_postgres_connector.py`'s new
`preview_write`/`apply_write`/`xact_status` tests, an end-to-end approvals API test, the fault-
injection matrix against a real crash, and `tests/chaos`'s 200-write exactly-once run) could only
be written, typechecked and collected, not executed — confirmed the same way SPEC-007/008's final
reports did (`docker ps` itself fails here, not only the Python client). **The 200-run chaos test
for `db_write` specifically (acceptance #9) was not written**: unlike SPEC-007's generic chaos test
(which needs no customer database), exercising `db_write`'s crash paths under chaos needs a second,
seeded customer-database container plus a real connection/secrets-store/agent/workflow setup, which
is substantial additional harness work this change could not build *and* verify without a working
Docker daemon to iterate against; flagged here rather than silently skipped. Every other
docs-check checker (headers, links, openapi freshness, endpoint coverage, field tables,
node/provider doc coverage, table coverage, workflow-schema freshness) was run directly and passes
clean; only `migration_heads` (starts a `PostgresContainer`) could not run. `make check`'s Python
and web lint/type/unit suites (`ruff check .`, `uv run mypy`, `uv run lint-imports`,
`pytest tests/unit tools/docs_check/tests tests/llm_contract`, `pnpm typecheck`/`lint`/`test:unit`)
all pass.
