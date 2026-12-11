---
status: implemented
owner: core/db_gateway
last_reviewed: 2026-11-30
purpose: The connections API (SPEC-005) - create/list/get/delete, the connection test, schema snapshots and the read-only query console.
---
# Connections API

Every route below is served synchronously by `apps/api` (not enqueued as a durable run): the
spec bounds each one's running time (connection test under 10s, a snapshot under 30s, a query by
`DB_STATEMENT_TIMEOUT_MS`), so they do not need the `202 Accepted` + `run_id` pattern reserved for
long operations (see `docs/api/README.md`). Every route accepts the standard `Idempotency-Key`
header for `POST`s; validation failures use the error envelope and may also carry FastAPI's own
auto-generated `detail` array for malformed JSON bodies (both convey the same information).

## POST /v1/connections

**Purpose:** save a new connection; credentials go to the secrets store, the row keeps only
references (R2).
**Auth:** single admin session (SPEC-003; not yet wired into this build — see the spec's open
questions).
**Idempotency:** `Idempotency-Key` header, per `docs/api/README.md`.
**Side effects:** writes a `connections` row with `status="untested"`; stores the read login (and
the write login and SSL root certificate, if given) in the secrets store; writes an `audit_log`
row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | project_id | string | yes | existing project id | Owning project. |
| body | name | string | yes | unique per project | Display name. |
| body | host | string | yes | — | Hostname or IP; validated against R3 before any connection. |
| body | port | integer | yes | 1-65535 | TCP port. |
| body | database | string | yes | — | Database name. |
| body | ssl_mode | string | yes | `disable` \| `require` \| `verify-full` | TLS mode. |
| body | read_user | string | yes | — | The read-only login's role name. |
| body | read_password | string | yes | write-only | Never returned; stored as a secret. |
| body | write_user | string | no | — | Optional write login's role name. |
| body | write_password | string | no | write-only | Required if `write_user` is set. |
| body | ssl_root_cert | string | no | PEM text | Private CA certificate; stored as a secret. |

Example request:
```json
{"project_id": "prj_01...", "name": "Pagila", "host": "sample-db", "port": 5432,
 "database": "pagila", "ssl_mode": "disable", "read_user": "dp_reader",
 "read_password": "***", "write_user": "dp_writer", "write_password": "***"}
```

### Response 201
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `conn_...`. |
| project_id | string | yes | Echoes the request. |
| name | string | yes | Echoes the request. |
| engine | string | yes | Always `"postgres"` in v1. |
| host | string | yes | Echoes the request. |
| port | integer | yes | Echoes the request. |
| database | string | yes | Echoes the request. |
| ssl_mode | string | yes | Echoes the request. |
| status | string | yes | `"untested"` right after creation. |
| last_tested_at | string (ISO 8601) \| null | yes | `null` until tested. |
| last_error | string \| null | yes | `null` until tested. |
| has_write_login | boolean | yes | Whether a write login was configured. |

Example response:
```json
{"id": "conn_01...", "project_id": "prj_01...", "name": "Pagila", "engine": "postgres",
 "host": "sample-db", "port": 5432, "database": "pagila", "ssl_mode": "disable",
 "status": "untested", "last_tested_at": null, "last_error": null, "has_write_login": true}
```

On `422` a malformed body instead gets FastAPI's own `detail` array (one entry per invalid field).

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 400 | validation_failed | a field is missing or malformed (`error.details`, or FastAPI's own `detail` array) | fix the field named in the response and retry |

### Notes
Passwords and the certificate are write-only: never echoed back, never logged (R10), stored only
under `secret://connections/<id>/read`, `.../write`, `.../ssl_root_cert`.

## GET /v1/connections

**Purpose:** list connections (connections list page, R11).
**Auth:** single admin session.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters in v1 (no pagination yet; the connection count is small).

### Response 200
An array of the same object as `POST /v1/connections`'s response (`id`, `project_id`, `name`,
`engine`, `host`, `port`, `database`, `ssl_mode`, `status`, `last_tested_at`, `last_error`,
`has_write_login`), ordered by name.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

None beyond the standard envelope.

### Notes
Used by the connections list page.

## GET /v1/connections/{connection_id}

**Purpose:** fetch one connection's details.
**Auth:** single admin session.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | connection_id | string | yes | `conn_...` | The connection to fetch. |

### Response 200
Same shape as `POST /v1/connections` (`id`, `project_id`, `name`, `engine`, `host`, `port`,
`database`, `ssl_mode`, `status`, `last_tested_at`, `last_error`, `has_write_login`). A malformed
`connection_id` instead yields `422` with FastAPI's own `detail` array.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no connection with that id in this tenant | stop; the id is wrong or was deleted |

### Notes
Used by the connection detail page's "Schema" and "Query" tabs.

## PATCH /v1/connections/{connection_id}

**Purpose:** edit an existing connection in place (PATCH semantics: every field optional, only
the fields given are changed - e.g. renewing a password alone, without resending the host or
port).
**Auth:** single admin session.
**Idempotency:** sending the same body twice is safe; the second call is a no-op on every already-
matching field.
**Side effects:** updates the `connections` row for any field given; rotates the stored
`read`/`write` secret if a new login is given (merging with the unchanged half of the pair - e.g.
a `read_password`-only body keeps the existing `read_user`); `remove_write_login: true` deletes the
write secret and clears `write_secret_ref`. Any change resets `status` to `"untested"` and clears
`last_error` (a changed host, credential or port must be re-tested before the connection is
trusted again); writes an `audit_log` row naming which fields changed, never their values (R10).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | connection_id | string | yes | `conn_...` | The connection to edit. |
| body | name | string | no | unique per project | New display name. |
| body | host | string | no | — | New hostname/IP; re-validated against R3. |
| body | port | integer | no | 1-65535 | New TCP port. |
| body | database | string | no | — | New database name. |
| body | ssl_mode | string | no | `disable` \| `require` \| `verify-full` | New TLS mode. |
| body | read_user | string | no | — | New read-login role name; omitted parts of the pair keep their current value. |
| body | read_password | string | no | write-only | New read-login password. |
| body | write_user | string | no | — | New write-login role name; adds a write login if none exists yet. |
| body | write_password | string | no | write-only | New write-login password. |
| body | ssl_root_cert | string | no | PEM text, or `""` to remove | New private CA certificate. |
| body | remove_write_login | boolean | no (default false) | — | Deletes the write login entirely; mutually exclusive with `write_user`/`write_password`. |

Example request (rotate only the read password):
```json
{"read_password": "new-password"}
```

### Response 200
Same shape as `POST /v1/connections` (`id`, `project_id`, `name`, `engine`, `host`, `port`,
`database`, `ssl_mode`, `status`, `last_tested_at`, `last_error`, `has_write_login`), reflecting
every change just applied. A malformed body instead yields `422` with FastAPI's own `detail`
array.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no connection with that id in this tenant | stop |

### Notes
Editing any field re-arms the "untested" state the same way a fresh connection starts in -
re-test before relying on it again.

## DELETE /v1/connections/{connection_id}

**Purpose:** delete a connection and its stored secrets (R2).
**Auth:** single admin session.
**Idempotency:** deleting an already-deleted connection returns `404` (deletion itself is
naturally idempotent: the end state is "gone" either way).
**Side effects:** removes the `connections` row, its `read`/`write`/`ssl_root_cert` secrets, and
writes an `audit_log` row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | connection_id | string | yes | `conn_...` | The connection to delete. |

### Response 204
No body. A malformed `connection_id` instead yields `422` with FastAPI's own `detail` array.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such connection | stop |
| 409 | conflict | one or more agents still reference this connection | remove or repoint those agents first; the response message names the conflict |

### Notes
The UI's delete confirm dialog explains the `409` case before the user confirms (R11).

## POST /v1/connections/{connection_id}/test

**Purpose:** run every R4 check for the read login (and the write login, if configured);
updates `status`, `last_tested_at`, `last_error`.
**Auth:** single admin session.
**Idempotency:** naturally idempotent (read-only checks); safe to repeat.
**Side effects:** connects to the customer database (never writes to it); updates the
`connections` row; writes an `audit_log` row. SPEC-018 R3: when the result is `ready`,
`REQUIRE_CONNECTION_ANALYSIS` is true and the connection has never had an analysis run (of any
outcome), also starts an analysis run (audit action `connection.analyze`, actor
`system:auto_analyze`). Re-tests never start a second one.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | connection_id | string | yes | `conn_...` | The connection to test. |

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| status | string | yes | `"ready"` or `"failed"`. |
| checks | array of object | yes | One entry per check (see below). |

Each `checks` entry (`CheckResultOut`):
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| name | string | yes | A stable check id, e.g. `no_table_write_privilege`, `write_support_version`, `pg_xact_status_callable` (SPEC-009 R3). |
| ok | boolean | yes | `false` fails the whole test (unless `is_warning`). |
| detail | string | yes | Human-readable detail, naming offending objects (up to 10). |
| is_warning | boolean | yes | `true` for checks that never fail the test (e.g. `BYPASSRLS`, write login has `DELETE`, reported as "DELETE on: ... (used by delete tools)"; `TRUNCATE`/`CREATE` are reported as "(allowed; the platform blocks these statements anyway)"). |

Example response:
```json
{"status": "ready", "checks": [
  {"name": "not_superuser", "ok": true, "detail": "dp_reader is not a superuser", "is_warning": false},
  {"name": "bypassrls", "ok": true, "detail": "dp_reader has BYPASSRLS", "is_warning": true}
]}
```

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such connection | stop |
| 422 | host_not_allowed | the host resolves to a blocked address (R3) | fix the host; see `docs/architecture/db-gateway.md` |

### Notes
The UI's test-results panel maps common failing `name`s to plain-language fix hints, including a
copy-to-clipboard SQL snippet for creating a safe read-only role (R11).

When a write login is configured, SPEC-009 R3 adds two write-login checks: `write_support_version`
(the server must be PostgreSQL 13+, needed for `pg_xact_status`-based crash reconciliation,
ADR-011 — fails the test on an older server) and `pg_xact_status_callable` (the write login can
call `pg_xact_status`). Both run alongside the existing write-login checks
(`has_writable_tables`, `no_delete_truncate_create`).

## POST /v1/connections/{connection_id}/schema-snapshots

**Purpose:** introspect the database now and store a snapshot (R8); returns the existing latest
snapshot unchanged if its content hash is identical.
**Auth:** single admin session.
**Idempotency:** naturally idempotent by content: re-running with no schema change returns the
same stored row.
**Side effects:** connects with the read login (read-only); may insert a `schema_snapshots` row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | connection_id | string | yes | `conn_...` | The connection to introspect. |

### Response 201
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `snap_...`. |
| connection_id | string | yes | Echoes the path. |
| content_hash | string | yes | sha256 of the canonical snapshot JSON. |
| taken_at | string (ISO 8601) | yes | When this row was stored (or first taken, if unchanged). |
| snapshot | object | yes | The full `SchemaSnapshot` (version, schemas, tables, enum_types); see `docs/architecture/db-gateway.md`. |

A malformed `connection_id` instead yields `422` with FastAPI's own `detail` array.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such connection | stop |
| 422 | host_not_allowed | the host resolves to a blocked address (R3) | fix the host |

### Notes
Runs synchronously with a 30s budget (R8); detail of any introspection failure surfaces via the
standard envelope.

## GET /v1/connections/{connection_id}/schema-snapshots/latest

**Purpose:** fetch the most recently stored snapshot without re-introspecting.
**Auth:** single admin session.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none (reads the platform database only).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | connection_id | string | yes | `conn_...` | The connection. |

### Response 200
Same shape as the `POST .../schema-snapshots` response (`id`, `connection_id`, `content_hash`,
`taken_at`, `snapshot`). A malformed `connection_id` instead yields `422` with FastAPI's own
`detail` array.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such connection, or no snapshot has been taken yet | take a snapshot first (the message names which) |

### Notes
Powers the connection detail page's "Schema" tab (schemas -> tables -> columns, with search).

## POST /v1/connections/{connection_id}/query

**Purpose:** run one validated, read-only SQL statement through the gateway (R6/R7/R9); used by
the UI's query console and for testing.
**Auth:** single admin session.
**Idempotency:** not applicable (read-only; safe to repeat, though results may differ if the data
changed).
**Side effects:** connects with the read login inside a read-only transaction; writes an
`audit_log` row with the SQL hash, length, referenced tables and outcome (never the parameter
values or full SQL text).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | sql | string | yes | <= 20,000 chars, single `SELECT` (R6) | The statement, using `:name` placeholders. |
| body | params | object | no | keys match every `:name` placeholder exactly | Parameter values, bound by the driver (never spliced into the text). |
| body | max_rows | integer | no (default 500) | 1-1000 | Row cap for this call. |

Example request:
```json
{"sql": "SELECT customer_id, first_name FROM customer WHERE customer_id = :id",
 "params": {"id": 1}, "max_rows": 100}
```

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| columns | array of object | yes | `{name, type, truncated}` per column (`truncated`: some value in this column was cut at 10,000 characters). |
| rows | array of array | yes | JSON-safe row values (R7: ISO timestamps, decimals/UUIDs as strings, `bytea` as `{"$bytes": n}`, arrays/`jsonb` preserved). |
| row_count | integer | yes | Rows actually returned (<= `max_rows`). |
| truncated | boolean | yes | `true` if more rows existed than `max_rows`. |
| duration_ms | number | yes | Execution time. |
| plan_cost | number \| null | yes | The `EXPLAIN` plan's total cost. |

A malformed request body (bad JSON shape, `max_rows` out of range) instead yields `422` with
FastAPI's own `detail` array.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no such connection | stop |
| 422 | multiple_statements \| not_select \| forbidden_statement \| table_not_allowed \| function_not_allowed \| parameter_mismatch \| too_complex | the validator rejected the statement (R6) | fix the SQL per the message; see `docs/architecture/db-gateway.md` for every code |
| 422 | query_too_expensive | the `EXPLAIN` plan exceeds the cost/row limit (R7) | narrow the query (add filters/`LIMIT`) |
| 422 | query_timeout | the statement did not finish in time (R7) | narrow the query or raise `DB_STATEMENT_TIMEOUT_MS` |
| 422 | host_not_allowed | the host resolves to a blocked address (R3) | fix the host |
| 503 | upstream_unavailable | no pooled connection became available within 10s (R5) | retry with backoff |

### Notes
The console shows each rejection's `code` and message directly (R11), plus the generic `detail`
array FastAPI attaches for malformed JSON bodies. `max_rows` above 1000 is rejected at the schema
level (`validation_failed`), per R9's `max_rows <= 1000`.
