---
status: approved
owner: core/practice
last_reviewed: 2026-11-29
purpose: Implement practice mode: run an agent against a scratch copy of the data and produce a "what would happen" report without touching the source database.
---
# SPEC-012: Practice runs

**Status:** approved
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

**R2 `PracticeTarget`.** `core/practice/target.py`: `async create(connection, tables, options) -> PracticeCopy` and `async destroy(copy)`.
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
