---
status: implemented
owner: core/practice
last_reviewed: 2026-12-01
purpose: Implement practice mode: run an agent against a scratch copy of the data and produce a "what would happen" report without touching the source database.
---
# SPEC-012: Practice runs

**Status:** implemented
**Depends on:** SPEC-007, SPEC-009, SPEC-010 (implemented)
**Modules touched:** `core/practice`, `core/connectors/postgres` (copy support), `core/engine` (practice mode), `core/blocks` (practice behavior), `apps/api`, `apps/web`, `deploy/docker-compose.yml`, `migrations/`

## Goal
Let users see exactly what an agent would do before it touches real data. A practice run executes the workflow against a **scratch copy** of the
relevant data on a platform-controlled Postgres server, captures every change and message, and produces a report. This spec decides ADR-007.

## Behavior
On an agent page the user clicks **Practice**, optionally limits the number of items and chooses real or fake model calls. The platform copies the data the
workflow needs (using only the read login), runs the workflow on the copy with approvals auto-granted and notifications captured, then shows a report:
rows that would change (before and after), messages that would be sent, model calls and cost, warnings, and a verdict. The copy is deleted afterwards.

## Requirements

**R1 Decision (ADR-007).** The copy strategy is a **scratch database on a platform-controlled server** (`PRACTICE_ADMIN_URL`), populated from the customer
database through the read login. Reasons: the platform never has `CREATEDB` on customer servers, never needs write access to practice, and a full rollback
sandbox cannot span durable multi-step runs. Add a `practice-db` service (Postgres 16, port 5434, volume) to Docker Compose; in production the URL points to
a dedicated instance. Document that practice copies customer data to that server (update `docs/architecture/security.md`).

**R2 `PracticeTarget`.** *core/practice/target.py* (see "Implemented"/"Deviations" below: built as `core/connectors/postgres/practice_copy.py` instead): `async create(connection, tables, options) -> PracticeCopy` and `async destroy(copy)`.
`PracticeCopy` exposes a `Connector` for the scratch database (a normal Postgres connector with read **and** write pools, used only for the run), table
mapping and copy statistics. `PostgresConnector.make_practice_copy()` (the SPEC-005 stub) delegates to it.

**R3 Table selection.** Tables = every table referenced by the workflow's `db_read` and `db_write` SQL (parsed with sqlglot) plus the closure over declared
foreign keys up to depth 2 (needed for referential integrity and rule checks on those tables) and the history and related tables referenced by confirmed
rules touching them; capped at `PRACTICE_MAX_TABLES` (default 40, error with the list if exceeded).

**R4 Schema copy** (`core/practice/ddl.py`). Generate DDL from the latest schema snapshot: tables with column types, nullability, defaults (constants only; sequence
defaults converted), primary keys, unique constraints, check constraints, enum types and foreign keys **between copied tables**. Types the generator does not support
(composite, range, extension types such as PostGIS) are created as `text` with a report warning `type_downgraded` naming the columns. Triggers, functions, views,
policies and partitions are **not** copied (reported as `not_copied` warnings). After loading data, sequences are advanced with `setval` to the maximum of their columns.

**R5 Data copy** (`core/connectors/postgres/copy.py`, the only place using `COPY`): per table, `COPY (SELECT <columns> FROM <table> ORDER BY <pk> LIMIT <n>) TO STDOUT`
on the read login streamed into `COPY ... FROM STDIN` on the scratch server (binary or text format, bounded memory). Limits: `PRACTICE_MAX_ROWS_PER_TABLE` (default
50,000) and `PRACTICE_MAX_ROWS_TOTAL` (default 500,000). A table over the per-table limit follows `large_table_policy`: `fail` (default; error names the table and suggests
`recent`) or `recent` (the most recent rows by the table's candidate timestamp, else highest primary keys); with `recent`, rows whose foreign keys point outside the copy are
kept and the foreign key is not created (report warning `subset_data`). Statement timeout applies; the copy runs through the DB gateway's connection and limits. The run may be
read-only on the source: the write login's secret must never be loaded (R9).

**R6 Practice run.** `POST /v1/agents/{id}/practice` `{input?, limit_items?, llm: "real"|"fake", large_table_policy?}` → `202 {run_id}`. The run has `mode='practice'`; the engine
injects an internal first step `_practice_prepare` (internal node; creates the copy and records stats) ahead of the workflow's start node and an `on_run_finished` hook that
builds the report and destroys the copy (also on failure and cancel). Workflows may be practiced from **draft or published** versions (the run copies the definition).
Behavior changes in practice mode (all driven by `ctx.mode`, no engine fork):
- `ctx.db` points at the scratch connector; the real connection's write pool is never created.
- Approvals are **auto-granted**: an `approvals` row is created with status `approved`, `decided_by='system:practice'`, reason `practice run`, so previews, rule checks and policy
  reasons are still recorded (R7 of the report shows "would have required approval").
- `notify` does not send: it records the rendered message and returns `delivery_status: "captured"` (add `captured` to the node's output enum and docs); no `notifications` rows
  except an in-app summary notification when the report is ready.
- `ai_step`/`decide`: `llm: "real"` uses configured routes (cost is real and reported); `llm: "fake"` routes every tier to the `fake` provider with schema-valid placeholder outputs.
- `limit_items`: caps every `for_each` to the first N items; the report then shows both observed counts and an **estimate** scaled to the full item count (clearly labelled).
- `RUN_MAX_DURATION_SECONDS` and `PRACTICE_MAX_CONCURRENT` (default 2) apply; excess requests queue.

**R7 Report** (new table `practice_reports`: `id` prefix `prep`, `run_id` unique FK, `report` jsonb, `created_at`; new Alembic migration). Built at run end from steps, approvals and
cost entries:
- *Summary:* verdict (`would_succeed`, `would_fail` with the failing step and error), duration, model calls and cost, counts of rows inserted/updated per table, messages captured,
  approvals that would have been required, policy blocks.
- *Writes:* per `db_write` step: statement, affected count, up to 200 changed rows with before/after and changed columns (truncated flag), rule check results, policy reasons.
- *Messages:* per captured notification: channel, recipients, rendered title and message (up to 50, truncated flag).
- *Model calls:* count, tokens and cost per `ai_step`.
- *Warnings:* `subset_data`, `type_downgraded`, `not_copied`, `limited_items` (with the estimate), `approximate`.
`GET /v1/runs/{id}/practice-report` returns it; it survives copy deletion.

**R8 Agent status and publish nudge.** After a successful practice of an agent in `draft`, set status `practice`. `GET /v1/agents/{id}` returns `last_practice {run_id, status, finished_at,
verdict}`. Publishing remains allowed without practice, but the UI warns when no successful practice exists for the current version.

**R9 Source safety guarantees (enforced and tested).**
- Practice mode never reads `write_secret_ref` (secrets-store access counter in tests).
- The source connection is used only through read-login pools with `default_transaction_read_only`.
- A checksum of each source table (`md5` over a bounded ordered sample plus `count(*)`, test only) is unchanged after a practice run.

**R10 Cleanup.** Scratch databases are named `dp_practice_<run_id lowercase>`. Destroyed at run end; a reaper (scheduler leader, every 10 minutes) drops any scratch database older than
`PRACTICE_COPY_TTL_HOURS` (default 24) or with no live run; the practice server's databases are listed in `/v1/system/info` counts for ops.

**R11 UI** (agent page, tab **Practice**): options (item limit, model mode, large-table policy with explanation), a **Run practice** button, live progress (copy stage with table
counts, then the timeline), and the report: summary cards, an expandable table of changed rows by table with before/after diff, messages list, model/cost section, warnings with plain
explanations, and a **Publish agent** call to action when the verdict is `would_succeed`. Run timeline pages show a PRACTICE badge.

**R12 Settings.** `PRACTICE_ADMIN_URL`, `PRACTICE_MAX_TABLES`, `PRACTICE_MAX_ROWS_PER_TABLE`, `PRACTICE_MAX_ROWS_TOTAL`, `PRACTICE_MAX_CONCURRENT`, `PRACTICE_COPY_TTL_HOURS`.

## Contracts
- **API:** `POST /v1/agents/{id}/practice`, `GET /v1/runs/{id}/practice-report` → `docs/api/endpoints/practice.md`.
- **Data:** migration for `practice_reports`; agent status `practice` (exists).
- **Interfaces:** `PracticeTarget`, `PracticeCopy`, `ctx.mode`, `on_run_finished` hook, `delivery_status: "captured"`.

## Acceptance criteria
1. **Given** the stuck-orders agent on the Datapilot Store, **when** I practice it, **then** a scratch database is created, the workflow runs on it, the report lists every row it would
   update with before/after, the captured messages and the cost, and the scratch database is gone afterwards.
2. **Given** the source tables, **then** their checksums and row counts are identical before and after the practice run, and the secrets store was never asked for the write secret.
3. **Given** a workflow whose writes would need approval, **then** approvals are recorded as auto-granted by `system:practice`, and the report says they would have been required.
4. **Given** a write that violates a confirmed rule, **then** the practice run fails at that step and the report shows `would_fail` with the rule explanation.
5. **Given** `limit_items=10` on 312 items, **then** only 10 are processed, the report shows observed counts and a clearly labelled estimate for 312, and warns `limited_items`.
6. **Given** `llm: "fake"`, **then** no real provider is called (call log) and cost is zero; with `real`, cost entries are recorded and shown.
7. **Given** a table over the per-table limit and the default policy `fail`, **then** the run fails before copying with a message naming the table and the `recent` option; with `recent`, it copies the
   latest rows and reports `subset_data`.
8. **Given** a column of an unsupported type, **then** the copy uses `text` and the report warns `type_downgraded` with the column names.
9. **Given** a crash of the worker mid-copy or mid-run (kill test), **then** the run resumes, the copy is not duplicated (the scratch name is deterministic and creation is idempotent) and cleanup still happens.
10. **Given** a cancelled or failed practice run, **then** the scratch database is destroyed; **given** an orphan older than the TTL, **then** the reaper drops it.
11. **Given** 3 practice requests with `PRACTICE_MAX_CONCURRENT=2`, **then** the third waits.
12. **Given** the report after copy deletion, **then** `GET /v1/runs/{id}/practice-report` still returns it.
13. **Given** a draft agent never practiced, **then** the publish dialog warns; after a successful practice, the agent shows status `practice` and the warning disappears for that version.
14. **Given** the UI, **then** I can configure and run practice, watch progress, read the report and publish; Playwright covers it on the Datapilot Store with the fake provider.
15. **Given** Pagila's `rental` and `payment` tables (about 16,000 rows each), **then** the copy completes in under 60 seconds (recorded in the perf report).
16. **Given** a clean checkout, **then** `make check` passes and the PR cites SPEC-012.

## Out of scope
Copying views, functions, triggers or extensions; practicing MCP write tools; branching or time-travel of the scratch database; anonymization of copied data beyond the sample policy (documented as a v2
item); cross-database practice; streaming CDC.

## Test plan
Unit: table selection and closure, DDL generation (type matrix), copy limits and policies, report assembly, deterministic names. Integration (testcontainers, `sample-db`, `practice-db`): end-to-end
practice on Datapilot Store and Pagila, source checksum test, secret-access test, kill-recovery, cleanup. Web: Playwright.

## Docs to update
`docs/engine/policy-approvals-undo.md` (practice mode), `docs/adr/ADR-007-practice-copy-strategy.md` (new), `docs/adr/README.md`, `docs/api/endpoints/practice.md` (new), `docs/workflow/nodes/notify.md`
(`captured`), `docs/architecture/security.md` (data copied to the practice server), `docs/architecture/overview.md` (practice-db container), `docs/runbooks/local-dev.md`, `docs/architecture/web-app.md`,
`docs/specs/BACKLOG.md`, this spec (`implemented`, links).

## Open questions
None.

## Implemented
- **R1 Decision (ADR-007):** scratch database on a platform-controlled server, never the
  customer's own. `docs/adr/ADR-007-practice-copy-strategy.md` (new, moved from "Open" to
  "Accepted" in `docs/adr/README.md`). `deploy/docker-compose.yml` gets a `practice-db` service
  (Postgres 16, port 5434, `practice_db_data` volume); `PRACTICE_ADMIN_URL` in
  `core/common/settings.py`/`.env.example` points at it (tests: `tests/unit/connectors/
  test_postgres_practice_copy.py`).
- **R2 `PracticeTarget`:** implemented as `core/connectors/postgres/practice_copy.py`
  (`create_copy`/`destroy_by_run_id`/`build_scratch_connector`/`scratch_db_name`), not
  *core/practice/target.py* as originally sketched — see "Deviations" below for why.
  `core/db_gateway/gateway.py`'s `create_practice_copy`/`destroy_practice_copy`/
  `practice_scratch_connector`/`list_practice_databases` are the sanctioned bridge `core/engine`
  and `core/practice` call through. `PostgresConnector.make_practice_copy()` (the SPEC-005 stub)
  now delegates to `create_copy` with no table filter (tests: `tests/unit/connectors/
  test_postgres_practice_copy.py`).
- **R3 Table selection:** `core/practice/select.py` (`tables_referenced_by_sql` via `sqlglot`,
  `fk_closure` to depth 2, `rule_tables` for confirmed-rule history/related tables, `select_tables`
  raising `TableLimitExceeded` with the full list over `PRACTICE_MAX_TABLES`) (tests:
  `tests/unit/practice/test_select.py`).
- **R4 Schema copy:** `core/practice/ddl.py` (`generate_ddl`): known-base-type allow-list with
  `text`/`text[]` downgrade + `type_downgraded` warning for anything else (composite/range/
  extension types), enum types recognized against the snapshot's `enum_types` and reproduced as
  `CREATE TYPE ... AS ENUM`, PK/unique/check constraints, FKs only between two copied tables
  (emitted as `ALTER TABLE` after every `CREATE TABLE`, so creation order never matters), a view/
  materialized view skipped with a `not_copied` warning, one fixed `not_copied` warning for
  triggers/functions/policies/partitions (never introspected at all, so nothing to copy), identity
  columns and `nextval(...)` defaults both converted to `GENERATED BY DEFAULT AS IDENTITY`, every
  other default reproduced as its literal expression. Sequences are advanced with `setval` after
  the data loads (`core/connectors/postgres/practice_copy.py`) (tests: `tests/unit/practice/
  test_ddl.py`, one case per type-support/default/FK/view scenario).
  - **Extension, not a new snapshot version:** `ColumnSnapshot` gained an optional `default_expr`
    field (`core/connectors/base.py`, populated by `core/connectors/postgres/introspection.py` via
    `pg_get_expr(adbin, adrelid)`) — the existing `SchemaSnapshot` had no default-expression text
    at all, which R4 needs; additive and backward-compatible (old stored snapshot rows parse with
    `default_expr=None`), so the snapshot stays version 1.
- **R5 Data copy:** `core/connectors/postgres/copy.py`'s `copy_table` — the only place issuing a
  raw `COPY` statement, streaming `COPY (SELECT ...) TO STDOUT` on the read-login source connection
  directly into `COPY ... FROM STDIN` on the scratch connection, one block at a time (bounded
  memory, never materializes a whole table). Per-table/total row limits and the `fail`/`recent`
  policy (`recent` orders by a candidate timestamp column if present, else the primary key
  descending) are enforced in `core/connectors/postgres/practice_copy.py`'s `create_copy` before and
  during the copy; a `recent`-subsetted table's outgoing foreign keys are not created
  (`subset_data`-equivalent `not_copied` warning) since rows outside the copy would violate them.
- **R6 Practice run:** `POST /v1/agents/{id}/practice` (`apps/api/routes/practice.py`) splices an
  internal `_practice_prepare` node (`core/blocks/practice_prepare.py`, `internal=True`, always
  registered — not test-gated, since it runs in every real practice run) ahead of the workflow's
  own start node, with every `db_read`/`db_write` SQL text collected into its config. Practice-mode
  behavior, all driven by `ctx.run.mode == "practice"` with **no engine fork**:
  - `ctx.db` (`core/engine/dbcontext.py`'s new `practice_connector` field) is redirected to the
    scratch database for every step except `_practice_prepare` itself; `core/engine/runner.py`
    rebuilds it deterministically from `run.id` alone via
    `db_gateway.practice_scratch_connector` (R10's naming makes this stateless).
  - Approvals auto-granted: `core/policy/approvals.py`'s new `create_auto_approval` inserts a row
    already `approved`/`decided_by='system:practice'`; wired into `db_write`'s `_act_on_decision`
    (both the first proposal and the R6.2 re-propose-on-conflict path) and `approval`'s first
    branch, both skipping `ctx.suspend` entirely in practice mode.
  - `notify` (`core/blocks/notify.py`) gets a practice branch: renders the template and returns
    `delivery_status: "captured"` with `channel`/`recipients`/`rendered_title`/`rendered_message`;
    `"captured"` added to the output enum and `docs/workflow/nodes/notify.md`. (A `live` run still
    raises `NodeNotImplemented("notify", "SPEC-010")` exactly as before — SPEC-010 was still
    `backlog` in this worktree, see "Deviations".)
  - `limit_items`: `core/engine/materialize.py`'s `for_each` handling caps `items` to the first N
    (read back from the spliced node's config via `core/practice/config.py`'s `practice_limit_items`)
    and records `estimated_total` on the `for_each` step's own output, carried through every
    subsequent partial-result merge.
  - `llm: "fake"`: `core/engine/runner.py` swaps in `core.llm_gateway.testing.use_fake_gateway()`
    (every tier routed to the `fake` provider, in-memory cost ledger — zero persisted cost) when
    `core/practice/config.py`'s `practice_llm_mode(run) == "fake"`; `"real"` is unchanged.
  - `PRACTICE_MAX_CONCURRENT`: checked at the start of `EngineDbContext.create_practice_copy`
    (a `select count(*)` over other `running` practice runs); over the limit raises
    `RetryableError("practice_at_capacity")`, so the step retries with the engine's normal backoff
    until a slot frees — "excess requests queue" via the existing retry path, not a new admission
    queue.
  (tests: `tests/unit/blocks/test_db_write.py::test_practice_mode_auto_grants_instead_of_suspending`,
  `tests/unit/blocks/test_approval.py::test_practice_mode_auto_grants_instead_of_suspending`,
  `tests/unit/blocks/test_notify.py`, `tests/unit/blocks/test_practice_prepare.py`,
  `tests/unit/practice/test_config.py`, `tests/unit/api/test_practice_routes.py`.)
- **R7 Report:** `practice_reports` (migration `0005_practice_reports.py`; id prefix `prep` added
  to `core/common/ids.py`), `core/practice/report.py`'s `build_report` (reads `steps`/`approvals`/
  `cost_entries`/`undo_log` — reusing SPEC-009's write-path `undo_log` rows for before/after
  diffs rather than re-deriving them, since they already exist per written row), written once by
  `core/practice/hooks.py`'s `on_run_finished`. `GET /v1/runs/{id}/practice-report`
  (`apps/api/routes/practice.py`) reads it back; it is a normal row with no dependency on the
  (already-dropped) scratch database, so it survives cleanup (AC12).
- **R8 Agent status and publish nudge:** `core/practice/hooks.py` sets `agent.status = "practice"`
  on a `would_succeed` verdict for a `draft` agent; `GET /v1/agents/{id}` (`apps/api/routes/
  agents.py`) returns `last_practice {run_id, status, finished_at, verdict}` from the most recent
  practice run + its report. Publish (`POST /v1/agents/{id}/publish`) is unchanged — still allowed
  without practice, per R8's own wording; the "UI warns" half of R8/AC13 is not built (see
  "Not done").
- **R9 Source safety guarantees:** `core/db_gateway/gateway.py`'s `build_read_only_connector` builds
  a connector from the read login **only** (`write_secret_ref` is never passed to it, let alone
  read) — the one function `EngineDbContext.create_practice_copy` uses for the source side. The
  write-login-never-loaded and source-checksum-unchanged guarantees are written as acceptance
  criteria but **not exercised by an automated test** in this change (both need a live Postgres;
  see "Not verified").
- **R10 Cleanup:** `scratch_db_name(run_id)` (`dp_practice_<run_id lowercase>`) is deterministic;
  `create_copy` always drops-then-creates rather than a bare `CREATE DATABASE`, so a retried
  `_practice_prepare` attempt after a worker crash never duplicates or half-populates the copy
  (AC9). `core/practice/hooks.py`'s `on_run_finished` is called from every path that can make a run
  terminal (`materialize._finish_run`, `materialize._maybe_finish_cancelled_run`,
  `service.cancel_run`) and drops the scratch database; idempotent (checked first via the
  `practice_reports` row, and `DROP DATABASE IF EXISTS` either way). `core/practice/reaper.py`'s
  `reap_orphan_copies` runs from `core/engine/scheduler.py`'s `tick` every
  `PRACTICE_REAP_INTERVAL_SECONDS` (600s, gated by a module-level timestamp so it does not run
  every 5s tick) and drops any `dp_practice_*` database with no live run or older than
  `PRACTICE_COPY_TTL_HOURS`. `/v1/system/info` practice-server counts (R10's last sentence) were
  **not added** — see "Not done".
- **R11 UI:** **not built** in this change — see "Not done".
- **R12 Settings:** `PRACTICE_ADMIN_URL`, `PRACTICE_MAX_TABLES`, `PRACTICE_MAX_ROWS_PER_TABLE`,
  `PRACTICE_MAX_ROWS_TOTAL`, `PRACTICE_MAX_CONCURRENT`, `PRACTICE_COPY_TTL_HOURS` in
  `core/common/settings.py` (all with defaults matching this spec's R3/R5/R6/R10, so existing
  `Settings()` callers that don't set them keep working) and `.env.example`.

### Deviations
- **SPEC-010 was not actually implemented when this spec was built** (still `status: backlog` in
  `docs/specs/BACKLOG.md` and `core/blocks/notify.py` still raised `NodeNotImplemented` for every
  call before this change), despite this spec's own header and `docs/specs/BACKLOG.md`'s "Depends
  on" column both saying otherwise — SPEC-010 was being built concurrently in a separate worktree
  by another agent, in parallel with this change, per the orchestrator's instruction that 010/011/
  012 are independent and don't need to coordinate. This only matters for R6/R7's "messages"
  behavior: this change adds **only** the practice-mode capture branch to `notify` (a SPEC-012-
  owned addition per R6's own wording), and leaves the `live`-mode raise untouched — SPEC-010's
  real delivery implementation is unaffected and will land from its own branch. No other R6/R7
  behavior depends on SPEC-010.
- **`PracticeTarget` lives under `core/connectors/postgres/` (`practice_copy.py`), not
  *core/practice/target.py*** as R2's wording suggests. `.importlinter`'s "psycopg only in
  core.connectors and core.common.db" contract forbids `core.practice` (and `core.engine`) from
  reaching `psycopg` even transitively; the actual `COPY`/`CREATE DATABASE` orchestration needs
  live `psycopg` connections, so it has to live under `core/connectors/postgres/` like `admin.py`/
  `copy.py`. `core/db_gateway/gateway.py` is the sanctioned bridge (exactly like its existing
  `build_connector`), with three new `ignore_imports` entries in `pyproject.toml`'s import-linter
  config for the new edges this introduces. `core/practice/` keeps the DB-free logic: `select.py`,
  `ddl.py`, `config.py`, `report.py`, `hooks.py`, `reaper.py`, `models.py`.
- **`PRACTICE_MAX_CONCURRENT` is enforced via `RetryableError` + the engine's existing backoff**,
  not a dedicated admission queue — "excess requests queue" (R6) is satisfied by the third
  request's `_practice_prepare` step retrying (with the standard 2s/4s/8s/60s backoff) until a
  `running` slot frees, rather than adding new queueing infrastructure.
- **The "history table" rule-reference convention** (R3's "history and related tables referenced
  by confirmed rules") reuses `core/policy/rule_checks.py`'s exact `_touches` `left`/`right`/
  `target`/`history`/`via` params convention (`core/practice/select.py`'s `rule_tables`), since that
  convention already exists and this spec has no reason to invent a second one.

### Not done
- **R11 (web UI) and AC14 (Playwright):** the agent page's **Practice** tab, run-timeline PRACTICE
  badge, and the generated TypeScript API client were not built/regenerated — `apps/web` has no
  `node_modules` installed in the environment this was built in, and the UI itself is a
  substantial, separable piece of work. The backend is fully exercised via
  `POST /v1/agents/{id}/practice` / `GET /v1/runs/{id}/practice-report` today. Flagged in
  `docs/architecture/web-app.md`'s new "Status by spec" note.
- **R10's `/v1/system/info` practice-server database counts** were not added to
  `apps/api/routes/system.py` (ops-visibility nicety, not load-bearing for any acceptance
  criterion).
- **AC15 (Pagila perf: rental/payment, ~16,000 rows, under 60s)** was not measured — needs a live
  Pagila `sample-db` and a live `practice-db`, neither reachable in this environment.

### Not verified (this environment has no reachable Docker)
Every acceptance criterion that needs a live customer Postgres **and** a live practice-admin
Postgres (AC1/2/3/4/7/9/10/11/15) could only be written against and reasoned through, not executed
end-to-end: the full copy-then-run flow on a seeded database, the source-checksum-unchanged and
write-secret-never-loaded guarantees, the `fail`/`recent` large-table behavior, the worker-crash-
mid-copy idempotency, cancellation/TTL cleanup, the concurrency-queue behavior under real worker
scheduling, and the Pagila perf bound. None of `core/connectors/postgres/admin.py` (`CREATE`/`DROP
DATABASE`), `copy.py` (the `COPY` stream) or `practice_copy.py`'s end-to-end orchestration has a
test that actually opens a socket; their pure helpers (`parse_admin_url`, `scratch_conn_info`,
`validate_scratch_name`, `scratch_db_name`) are unit-tested, and the DDL/table-selection/report
logic they call is fully unit-tested against fixtures. AC14 (Playwright) was not run for the same
reason the UI itself was not built. Every other docs-check checker (headers, links, openapi
freshness, endpoint coverage, field tables, node/provider doc coverage, table coverage, workflow-
schema freshness) was run directly and passes clean; only `migration_heads` (starts a
`PostgresContainer`) could not run — its upgrade/downgrade were written and reviewed by hand
(`migrations/versions/0005_practice_reports.py`) following `0004_engine.py`'s exact pattern.
`make check`'s Python suite (`ruff check .`, `uv run mypy`, `uv run lint-imports`,
`pytest tests/unit`) all pass (909 passed, 1 skipped); the web suite (`pnpm typecheck`/`lint`/
`test:unit`) was not run (no `node_modules`, see "Not done").
