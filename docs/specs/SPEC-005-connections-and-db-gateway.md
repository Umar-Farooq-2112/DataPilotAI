---
status: implemented
owner: core/db_gateway
last_reviewed: 2026-11-29
purpose: Connect PostgreSQL databases safely: connections API, the Postgres connector, SQL validation and limits, schema introspection and the connection UI.
---
# SPEC-005: Connections and DB gateway

**Status:** implemented
**Depends on:** SPEC-001, SPEC-002 (implemented), SPEC-003 (UI and `require_admin`)
**Modules touched:** `core/connectors`, `core/db_gateway`, `core/common` (settings), `apps/api`, `apps/web`, `tests/`

## Goal
Let a user connect a PostgreSQL database, prove the logins are safe, read its structure, and run read-only
queries through one hardened gateway. This gateway is the only code that talks to customer databases; every
later spec (analysis, nodes, MCP) relies on its guarantees.

## Behavior
The user adds a connection (host, port, database, TLS mode, read login, optional write login). The platform
stores the passwords in the secrets store and tests the connection: it connects, verifies the read login has no
write ability, checks the write login, and reports each check. The user then browses the database's schema and can
run read-only SQL in a console. Every query passes validation, limits and cost checks before it runs.

## Requirements

**R1 Connector interface and Postgres implementation.** `core/connectors/base.py` defines `Connector` exactly as in
`docs/architecture/overview.md`. `core/connectors/postgres/` implements it with `psycopg` 3 async and
`psycopg_pool` (new dependency allowed: `psycopg_pool`). `preview_write`, `apply_write` and `make_practice_copy`
raise `NotImplementedYet("SPEC-009")` / `("SPEC-012")` with a clear message; the read side and introspection are
complete.

**R2 Connection storage.** `POST /v1/connections` saves the connection; passwords go to the secrets store under
`secret://connections/<conn_id>/read` and `.../write`; the row keeps only references (SPEC-002 columns). Optional
`ssl_root_cert` (PEM text) is stored the same way (`.../ssl_root_cert`) for private certificate authorities.
`ssl_mode` is `disable`, `require` or `verify-full`. Deleting a connection returns `409 conflict` while agents
reference it; otherwise it removes the row and its secrets.

**R3 Network safety.** Before connecting, resolve the host and validate every resolved address:
- Always block link-local and cloud-metadata ranges (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254`) and the
  unspecified and multicast addresses.
- When `APP_ENV=prod`, also block private, loopback and carrier-grade NAT ranges unless `ALLOW_PRIVATE_HOSTS=true`.
  In `local` and `test`, private ranges are allowed (the sample database is private).
- Connect to the validated IP using libpq's `hostaddr` while keeping `host` for TLS verification, so DNS cannot
  change between the check and the connection (DNS rebinding).
Violations return `422 policy_blocked` with code `host_not_allowed`.

**R4 Connection test.** `POST /v1/connections/{id}/test` returns a structured result and updates `status`,
`last_tested_at`, `last_error`. Checks, each reported with `name`, `ok`, `detail`:
- *Read login:* connects with the requested TLS mode (and reports whether TLS is in use); server version; the role
  is not superuser and lacks `CREATEROLE`, `CREATEDB`, `REPLICATION`; it is not a member of `pg_write_all_data`,
  `pg_execute_server_program`, `pg_read_server_files`, `pg_write_server_files`, `pg_signal_backend`; no
  `INSERT/UPDATE/DELETE/TRUNCATE` privilege on any table, no `UPDATE` on any sequence, no `CREATE` on any schema
  or on the database (use `has_table_privilege`, `has_sequence_privilege`, `has_schema_privilege`,
  `has_database_privilege` and `pg_has_role`; never test by attempting a write). Failures list up to 10 offending
  objects. `BYPASSRLS` produces a warning, not a failure.
- *Write login (if configured):* connects; not superuser; has `UPDATE` or `INSERT` on at least one table (else a
  warning "no writable tables"); warn if it has `DELETE`, `TRUNCATE` or `CREATE` (allowed, but the platform blocks
  those statements anyway).
- `status` becomes `ready` only if the read-login checks pass and any configured write login connects; otherwise
  `failed` with the first failing check in `last_error`.
The test never modifies the database and runs in under 10 seconds (statement timeout 5 s per check).

**R5 Pooling and session safety.** One pool per connection and login, created lazily: max `DB_POOL_MAX` (default 5)
connections, idle close after 300 s, `application_name = 'datapilot'`. Read sessions set
`default_transaction_read_only = on`, `statement_timeout = DB_STATEMENT_TIMEOUT_MS` (default 30000) and
`idle_in_transaction_session_timeout = 30000` at connect time. Pools are closed on shutdown. A request that waits
more than 10 s for a pooled connection fails with `503 upstream_unavailable`.

**R6 SQL validator.** `core/db_gateway/validator.py` (pure functions, no I/O) parses with `sqlglot` (dialect
`postgres`) and returns a `ValidatedSQL` (the normalized statement, named parameters, referenced tables, statement
type) or raises `SqlRejected(code, message)`. A read statement is accepted only if **all** hold:
1. Exactly one statement; no trailing statements; comments are ignored but never hide a second statement.
2. The statement is a `SELECT` (including `WITH ... SELECT`, `UNION`, subqueries, joins, `LATERAL`); no `INTO`,
   no locking clauses (`FOR UPDATE`, `FOR SHARE`), and no data-modifying CTEs.
3. Not `COPY`, `CALL`, `DO`, `SET`, `RESET`, `LISTEN`, `NOTIFY`, `VACUUM`, `ANALYZE`, `EXPLAIN` of anything,
   `BEGIN`/`COMMIT`/`ROLLBACK`, `PREPARE`/`EXECUTE`, `GRANT`/`REVOKE`, or any DDL.
4. Every table reference (including inside subqueries, excluding CTE names) is in `allowed_tables`
   (`schema.table`; unqualified names resolve against `search_path = public`). References to `pg_catalog`,
   `information_schema` and `pg_toast` are rejected for user-supplied SQL (the connector's own introspection uses
   trusted internal queries instead).
5. No call to a denied function: any `pg_sleep*`, `pg_read_*`, `pg_ls_*`, `pg_stat_file`, `lo_*`, `dblink*`,
   `pg_terminate_backend`, `pg_cancel_backend`, `pg_advisory_*` / `pg_try_advisory_*`, `set_config`,
   `pg_reload_conf`, `pg_rotate_logfile`, `nextval`, `setval`, `currval`, `query_to_xml*`, `xmlparse`-family
   functions that execute queries, `pg_logical_*`, `pg_replication_*`, `txid_*`, `current_setting` of anything
   starting with `datapilot`, and any function in the `pg_catalog` schema not on a small allow-list of ordinary
   functions (string, math, date/time, aggregate and window functions, `coalesce`, `nullif`, `greatest`, `least`,
   `jsonb_*`, `array_*`, `generate_series`, `unnest`). Quoted and mixed-case spellings are normalized first.
6. Parameters use `:name` placeholders only; the declared parameter set must equal the supplied one; values are
   passed to the driver separately, never spliced into the text. Literal constants inside the SQL are allowed.
7. Statement length <= 20,000 characters; nesting depth <= 30.
`allowed_tables` is an argument; the API passes every table the read login can see (from introspection).
Rejections carry a stable `code` (`multiple_statements`, `not_select`, `forbidden_statement`, `table_not_allowed`,
`function_not_allowed`, `parameter_mismatch`, `too_complex`).

**R7 Execution limits.** `Connector.run_read(sql, limits)` enforces, in this order:
1. `EXPLAIN (FORMAT JSON)` (no `ANALYZE`) on the validated statement; reject with `422 policy_blocked`, code
   `query_too_expensive` when total plan cost exceeds `DB_MAX_PLAN_COST` (default 1,000,000) or estimated rows exceed
   `DB_MAX_PLAN_ROWS` (default 10,000,000); the message includes the numbers.
2. Execute through a server-side cursor inside a read-only transaction, fetch at most `max_rows + 1` (default
   `max_rows` 500, caller maximum 10,000), then close the cursor. If more than `max_rows` rows existed,
   `truncated = true` and the extra row is dropped.
3. `statement_timeout` from R5 plus a client-side timeout that cancels the query; a timeout returns
   `422 policy_blocked`, code `query_timeout`.
Result type: `ResultSet(columns=[{name,type}], rows, row_count, truncated, duration_ms, plan_cost)`. Values are
made JSON-safe: timestamps as ISO strings, `Decimal` as strings, `UUID` as strings, `bytea` as
`{"$bytes": <length>}` (content omitted), text longer than 10,000 characters cut with a `{"$truncated": true}`
marker in the column metadata, arrays and `jsonb` preserved.

**R8 Introspection.** `Connector.introspect()` returns a `SchemaSnapshot` (version 1) built from trusted
`pg_catalog` queries run with the read login: schemas (excluding system ones), tables, partitioned tables, views,
materialized views, columns (name, type, nullable, has_default, identity, generated, comment), primary keys,
foreign keys (columns and referenced columns), unique constraints, indexes (columns, unique), check constraints
(expression text), enum types with labels, estimated row counts (`reltuples`), and object comments. Only objects on
which the read login has `SELECT` appear. The snapshot format is documented in `docs/architecture/db-gateway.md`.
`POST /v1/connections/{id}/schema-snapshots` runs it synchronously (limit 30 s) and stores a `schema_snapshots` row
with a `content_hash`; if the hash equals the latest snapshot, it returns that one. `GET
/v1/connections/{id}/schema-snapshots/latest` returns the latest.

**R9 Read-only query endpoint.** `POST /v1/connections/{id}/query` `{sql, params, max_rows}` runs a validated read
through the gateway with `max_rows <= 1000` and returns the `ResultSet`. It exists for the UI console and for
testing; it writes an audit row with the SQL hash, length, referenced tables and outcome.

**R10 Logging and audit.** Every gateway execution logs `sql_hash`, tables, duration, rows, truncated, outcome and
the connection id (never parameter values or passwords). Connection create, update, delete and test write audit
rows.

**R11 UI.**
- *Connections list:* table with name, database, status badge, last tested; "Add connection" button.
- *Add/edit form:* all fields; password and certificate fields are write-only (blank means unchanged on edit);
  buttons "Save" and "Save and test".
- *Test results panel:* each check with a pass, warning or fail state and its detail; plain-language fix hints for
  the common failures (for example "read login can write: use a login that only has SELECT"), including a
  copy-to-clipboard SQL snippet that creates a safe read-only role.
- *Connection detail:* tabs "Schema" (schemas → tables → columns with type, PK/FK badges, estimated rows, comments;
  search box) and "Query" (SQL editor with parameter fields, result table, truncation notice, and a clear display of
  rejection codes and messages).
- Delete with a confirm dialog explaining the 409 case.

**R12 Settings.** Add `DB_POOL_MAX`, `DB_STATEMENT_TIMEOUT_MS`, `DB_MAX_PLAN_COST`, `DB_MAX_PLAN_ROWS`,
`ALLOW_PRIVATE_HOSTS` to settings and `.env.example`.

## Contracts
- **API:** `POST/GET /v1/connections`, `GET/DELETE /v1/connections/{id}`, `POST /v1/connections/{id}/test`,
  `POST /v1/connections/{id}/schema-snapshots`, `GET /v1/connections/{id}/schema-snapshots/latest`,
  `POST /v1/connections/{id}/query` → `docs/api/endpoints/connections.md`.
- **Data:** uses `connections`, `schema_snapshots`, `audit_log`; no migration expected.
- **Interfaces:** `Connector` (read side), `ValidatedSQL`, `SqlRejected`, `ResultSet`, `SchemaSnapshot`.

## Acceptance criteria
1. **Given** the sample Pagila database and `dp_reader`, **when** I add a connection and test it, **then** status is
   `ready`, TLS state is reported, and every read-login check passes.
2. **Given** a login that can `INSERT` on a table (created in the test), **then** the test fails with a check naming
   the table; likewise for superuser, `CREATEROLE`, membership in `pg_write_all_data`, `UPDATE` on a sequence and
   `CREATE` on a schema.
3. **Given** `dp_writer`, **then** the write checks report connection OK and warn nothing about DELETE (it has none);
   a write login with `DELETE` produces the warning.
4. **Given** an address in `169.254.0.0/16`, **then** creating or testing the connection returns `422
   policy_blocked/host_not_allowed`; in `APP_ENV=prod` a private address is blocked unless `ALLOW_PRIVATE_HOSTS=true`;
   the connection uses `hostaddr` (verified by a test that rebinds a fake resolver between check and connect).
5. **Given** the validator corpus in `tests/fixtures/sql/` (at least 40 allowed and 60 rejected statements, covering
   stacked queries, comment tricks, dollar quoting, `SELECT INTO`, locking clauses, data-modifying CTEs, `COPY`, `DO`,
   `SET`, `EXPLAIN`, quoted and mixed-case denied functions, system catalogs, schema-qualified and subquery tables not
   in the allow-list), **then** every statement gets its expected verdict and rejection `code`.
6. **Given** each accepted corpus statement run with `dp_reader` against Chinook, **then** it succeeds and table
   checksums are unchanged; **given** each rejected write statement run directly with `dp_reader`, **then** the
   database itself also refuses it (defense in depth).
7. **Given** a Cartesian join over large tables, **then** `run_read` returns `422 query_too_expensive` with the cost
   and row numbers before executing anything.
8. **Given** a query returning more than `max_rows`, **then** `truncated` is true and exactly `max_rows` rows return;
   given `max_rows` above 10,000, **then** the value is rejected.
9. **Given** `DB_STATEMENT_TIMEOUT_MS=1000` and a slow but cheap-looking query, **then** it ends with `query_timeout`
   and the connection returns to the pool healthy.
10. **Given** 8 concurrent queries and `DB_POOL_MAX=5`, **then** at most 5 server connections exist
    (`pg_stat_activity` check) and all queries complete.
11. **Given** values in several types, **then** the `ResultSet` JSON-safe forms match R7 (timestamps, decimals, uuids,
    `bytea`, long text, arrays, `jsonb`).
12. **Given** Pagila, **then** the snapshot contains the expected tables, primary and foreign keys, enum types, views
    and row estimates; running the snapshot twice stores one row (same hash); changing a column changes the hash.
13. **Given** a login that can `SELECT` only some tables, **then** only those tables appear in the snapshot and in
    `allowed_tables`.
14. **Given** a parameterized query with mismatched parameters, **then** it is rejected with `parameter_mismatch`;
    a parameter value containing SQL text is treated as data (no injection).
15. **Given** a created connection, **then** no password appears in the database, API responses, logs or audit rows;
    the secrets store holds them under the documented references.
16. **Given** a connection with agents, **when** I delete it, **then** `409`; without agents, it is removed with its
    secrets.
17. **Given** the UI, **then** I can add, test, browse the schema, run a query, see a rejection with its code, and
    delete; Playwright covers add + test + browse + query against the sample database.
18. **Given** a scan of the repo, **then** `psycopg` is imported only in `core/connectors` and `core/common/db.py`.
19. **Given** a clean checkout, **then** `make check` passes and the PR cites SPEC-005.

## Out of scope
Writes (preview, apply, undo: SPEC-009), practice copies (SPEC-012), profiling and meaning inference (SPEC-008),
MySQL, SSH tunnels, connection poolers like PgBouncer, row-level security awareness, per-user query permissions.

## Test plan
Unit: validator corpus and property tests (Hypothesis, new dev dependency allowed) that no accepted statement
contains a second statement or a denied function; result serialization; host validation. Integration
(testcontainers plus the seeded sample databases): connection test checks with purpose-built roles, limits, pool,
timeouts, introspection, snapshot hashing, secrets handling. Web: Playwright flow.

## Docs to update
`docs/api/endpoints/connections.md` (new), `docs/architecture/db-gateway.md` (new: validator rules and codes, limits,
pool, snapshot format, network safety), `docs/runbooks/connect-a-database.md` (new: how to create a safe read-only
and a write role in Postgres, with SQL), `docs/architecture/web-app.md` (connection pages),
`docs/architecture/security.md` (reference the validator), `docs/specs/BACKLOG.md`, this spec (`implemented`, links).

## Open questions
None at spec-approval time. Two decisions made during implementation, recorded below.

## Implemented
- **R1 Connector interface and Postgres implementation:** `core/connectors/base.py` (`Connector`
  protocol, `ValidatedSQL`, `Limits`, `ResultSet`, `SchemaSnapshot` and nested types,
  `NotImplementedYet`, `QueryTooExpensive`, `QueryTimeout`, `PoolTimeout`); `core/connectors/postgres/`
  (`connector.py`, `pool.py`, `network.py`, `introspection.py`, `checks.py`, `serialize.py`).
  `preview_write`/`apply_write` raise `NotImplementedYet("SPEC-009")`; `make_practice_copy` raises
  `NotImplementedYet("SPEC-012")` (tests: `tests/integration/test_postgres_connector.py`).
- **R2 Connection storage:** `core/db_gateway/gateway.py` (`create_connection`,
  `list_connections`, `get_connection`, `delete_connection`); secrets under
  `secret://connections/<id>/{read,write,ssl_root_cert}`. **Decision:** the `connections` table
  (SPEC-002) has no `read_user`/`write_user` columns, only secret refs, and this spec's contract
  says "no migration expected" — so each secret value stores `{"username", "password"}` JSON
  (`core/db_gateway/gateway.py`'s `_encode_login`/`_decode_login`) instead of the password alone.
- **R3 Network safety:** `core/connectors/postgres/network.py` (tests:
  `tests/unit/connectors/test_network.py`, including a DNS-rebinding simulation).
- **R4 Connection test:** `core/connectors/postgres/checks.py`,
  `core/db_gateway/gateway.py`'s `test_connection` (tests: `tests/integration/test_postgres_connector.py`).
- **R5 Pooling and session safety:** `core/connectors/postgres/pool.py` (tests:
  `tests/integration/test_postgres_connector.py::test_pool_max_is_enforced` and the
  timeout-then-pool-still-healthy case).
- **R6 SQL validator:** `core/db_gateway/validator.py`; corpus
  `tests/fixtures/sql/{allowed,rejected}.json` (41 allowed / 80 rejected); tests:
  `tests/unit/db_gateway/test_validator.py` (127 cases, including Hypothesis property tests).
- **R7 Execution limits:** `PostgresConnector.run_read`/`_check_plan`/`_execute`/`_fetch_rows` in
  `core/connectors/postgres/connector.py`; JSON-safe serialization in
  `core/connectors/postgres/serialize.py` (tests: `tests/unit/connectors/test_serialize.py`,
  `tests/integration/test_postgres_connector.py`).
- **R8 Introspection:** `core/connectors/postgres/introspection.py`;
  `core/db_gateway/gateway.py`'s `create_schema_snapshot`/`get_latest_schema_snapshot`/
  `compute_content_hash`; endpoints in `apps/api/routes/connections.py` (tests:
  `tests/integration/test_postgres_connector.py::test_introspect_returns_expected_schema` and
  `test_introspect_hides_tables_without_select`).
- **R9 Read-only query endpoint:** `core/db_gateway/gateway.py`'s `run_query`,
  `POST /v1/connections/{id}/query` in `apps/api/routes/connections.py`.
- **R10 Logging and audit:** every `core/db_gateway/gateway.py` mutation calls
  `core.common.audit.record_audit`; the query path logs `sql_hash`/length/tables/duration/rows/
  truncated/outcome, never parameter values or raw SQL text.
- **R11 UI:** `apps/web/app/connections/page.tsx` (list, add/edit form, delete with confirm),
  `apps/web/app/connections/[id]/page.tsx` (Test results with fix hints and a copy-ready safe-role
  snippet, Schema with search, Query console with rejection codes);
  `apps/web/lib/api-client/connections.ts`. **Decision/gap:** SPEC-003 (web app shell: layout,
  nav, auth guard, shared components, `require_admin`) is being built in parallel and is not
  merged into this wave, so these are plain standalone pages with no shared chrome and no session
  auth; `apps/api/deps.py`'s `tenant_db_session` is a temporary stand-in that resolves v1's single
  tenant directly. Follow-up once SPEC-003 merges: wire these pages into its layout/nav and gate
  the API routes with `require_admin`. No Playwright coverage yet for the same reason.
- **R12 Settings:** `DB_POOL_MAX`, `DB_STATEMENT_TIMEOUT_MS`, `DB_MAX_PLAN_COST`,
  `DB_MAX_PLAN_ROWS`, `ALLOW_PRIVATE_HOSTS` in `core/common/settings.py` and `.env.example`.
- **API routes:** `apps/api/routes/connections.py`, `apps/api/deps.py`; typed error codes via
  `apps/api/errors.py`'s `ApiError` (registered in `apps/api/app.py`).
- **Import boundaries:** `pyproject.toml`'s `.importlinter` psycopg contract gained three
  documented `ignore_imports` entries for the one legitimate path
  (`apps.api.routes.connections -> core.db_gateway.gateway -> core.connectors.postgres.*`);
  `tests/unit/test_import_linter_contracts.py` passes with all four contracts kept.
- **Not run this session:** `tests/integration/test_postgres_connector.py` and the
  Docker-dependent part of `make docs-check` (`migration_heads`) need Docker/testcontainers; the
  Docker daemon in this sandbox stopped answering its named pipe partway through the session
  (confirmed reachable earlier via `docker version`, then `docker ps` failing the same way from
  both the CLI and docker-py). The test file collects cleanly and passed static review; it should
  run in CI (Linux, Docker always available) or any environment with a live Docker daemon.
