---
status: implemented
owner: core/db_gateway
last_reviewed: 2026-11-29
purpose: How to create a safe read-only role and a write role in Postgres, and what the R4 connection test checks.
---
# Connect a database

Datapilot connects to PostgreSQL with two logins: a **read login** used for the knowledge map,
reads and MCP read tools, and an optional **write login** used only by the DB gateway's write
path (SPEC-009). Both are tested on connect (`POST /v1/connections/{id}/test`); the read login
must prove it cannot write.

## Create a safe read-only role

```sql
CREATE ROLE dp_reader LOGIN PASSWORD 'choose-a-strong-password';

-- make sure it can never create objects, even by inheriting a public grant
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO dp_reader;

GRANT SELECT ON ALL TABLES IN SCHEMA public TO dp_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO dp_reader;
```

Repeat the last two lines for any other schema Datapilot should read. Do **not** grant
`CREATEROLE`, `CREATEDB`, `REPLICATION`, superuser, or membership in `pg_write_all_data`,
`pg_execute_server_program`, `pg_read_server_files`, `pg_write_server_files` or
`pg_signal_backend` — the connection test fails each of these explicitly (R4).

## Create a write role (optional, for SPEC-009's write nodes)

```sql
CREATE ROLE dp_writer LOGIN PASSWORD 'choose-a-different-strong-password';

GRANT USAGE ON SCHEMA public TO dp_writer;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO dp_writer;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO dp_writer;
```

`DELETE`, `TRUNCATE` and `CREATE` are not required and produce a warning (not a failure) if
granted — the platform blocks those statements at the SQL-validator layer regardless (R6), but a
role that can't perform them at all is the safer default (defense in depth, R6 acceptance #6).

## What the connection test checks (R4)

**Read login:** connects with the requested TLS mode; reports the server version and whether TLS
is in use; the role is not superuser and lacks `CREATEROLE`/`CREATEDB`; it is not a member of the
dangerous built-in roles above; it has no `INSERT`/`UPDATE`/`DELETE`/`TRUNCATE` privilege on any
table, no `UPDATE` on any sequence, and no `CREATE` on any schema or the database. `BYPASSRLS`
produces a warning, not a failure. Failures list up to 10 offending objects.

**Write login (if configured):** connects; is not superuser; has `UPDATE` or `INSERT` on at least
one table (otherwise a "no writable tables" warning); a warning (not a failure) if it has
`DELETE`, `TRUNCATE` or `CREATE`.

The connection becomes `ready` only if every read-login check passes and the write login (if any)
connects; otherwise it is `failed`, with the first failing check's detail in `last_error`. The
test never writes to the customer database and runs in under 10 seconds.

## Troubleshooting common failures
| Failure | Fix |
| --- | --- |
| "read login can write" (any `no_*_privilege` check) | The role was granted write/DDL rights by mistake, often by inheriting a `PUBLIC` grant. Run the `REVOKE`/`GRANT` block above again — it explicitly revokes `CREATE ON SCHEMA public FROM PUBLIC` first for this reason. |
| "is a superuser" / "has CREATEROLE/CREATEDB" | Use a dedicated, non-superuser role; never point Datapilot at `postgres` or another admin login. |
| "is a member of pg_write_all_data" (or similar) | `REVOKE pg_write_all_data FROM dp_reader;` (and likewise for the other dangerous built-in roles). |
| `host_not_allowed` | The host resolves to a blocked address range (link-local, cloud metadata, or — in `APP_ENV=prod` — a private range without `ALLOW_PRIVATE_HOSTS=true`). See `docs/architecture/db-gateway.md`'s network-safety section. |
| "no writable tables" (write login) | Expected if the write login genuinely has nothing to write yet; grant `SELECT, INSERT, UPDATE` on the tables agents should be able to change. |

## See also
`docs/architecture/db-gateway.md` (validator, limits, pooling, snapshot format, network safety),
`docs/api/endpoints/connections.md` (the HTTP contract), `docs/architecture/security.md`
(guardrail layers).
