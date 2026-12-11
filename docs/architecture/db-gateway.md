---
status: implemented
owner: core/db_gateway
last_reviewed: 2026-11-29
purpose: The SQL validator's rules and rejection codes, execution limits, pooling, the schema snapshot format and network safety (SPEC-005).
---
# DB gateway

`core/db_gateway` and `core/connectors` are the only modules that talk to customer databases
(`CLAUDE.md`). `core/connectors/postgres` holds every `psycopg`-touching detail (pooling,
introspection, the read path, the connection test checks); `core/db_gateway/validator.py` is a
pure, no-I/O module that decides whether a piece of user-supplied SQL is allowed to run at all.
`core/db_gateway/gateway.py` is the one place that composes a `connections` row, the secrets
store and a `Connector` for the API routes in `apps/api/routes/connections.py`.

## The SQL validator (R6)

`core.db_gateway.validator.validate_sql(sql_text, *, allowed_tables, params)` parses with
`sqlglot` (dialect `postgres`) and either returns a `ValidatedSQL`
(`core.connectors.base.ValidatedSQL`: normalized SQL text, the bound parameter values, the
referenced tables) or raises `SqlRejected(code, message)`.

**Normalization, not pass-through.** The executed SQL is `tree.sql(dialect="postgres")` —
regenerated from the validated AST, not the caller's original text. This also converts `:name`
placeholders into the `%(name)s` form `psycopg` expects. Running the regenerated text (not a copy
of untrusted input) closes a class of parser-mismatch attacks: whatever sqlglot accepted is
exactly what the database sees.

### Rejection codes
| Code | Meaning |
| --- | --- |
| `multiple_statements` | More than one real statement was found (bare `;`s with no content on either side are ignored, so a leading or trailing semicolon alone is fine). |
| `not_select` | The statement isn't a `SELECT`/set operation at all (`COPY`, `CALL`, `DO`, `SET`, `RESET`, `LISTEN`, `NOTIFY`, `VACUUM`, `EXPLAIN`, `BEGIN`/`COMMIT`/`ROLLBACK`, `PREPARE`/`EXECUTE`, `GRANT`/`REVOKE`, any DDL, `INSERT`/`UPDATE`/`DELETE`/`TRUNCATE`), or it doesn't parse as SQL at all, or it is `SELECT INTO`. |
| `forbidden_statement` | A `SELECT`/set operation with a locking clause (`FOR UPDATE`/`FOR SHARE`, including inside a subquery) or a data-modifying CTE (`WITH x AS (INSERT/UPDATE/DELETE ...) SELECT ...`). |
| `table_not_allowed` | A referenced table (including inside subqueries and joins, excluding the query's own CTE names) is not in `allowed_tables`, or is in `pg_catalog`/`information_schema`/`pg_toast` (rejected outright for user SQL, regardless of `allowed_tables`). |
| `function_not_allowed` | A denied function (file/process access, sleep, advisory locks, sequence functions, replication/logical-decoding functions, `current_setting` of a `datapilot`-prefixed key, or any `pg_catalog`-qualified call not on the small ordinary-function allow-list). Matching is on the unquoted, case-folded name, so `PG_SLEEP(1)` and `"PG_SLEEP"(1)` are caught the same as `pg_sleep(1)`. |
| `parameter_mismatch` | The declared `:name` placeholders don't exactly match the supplied parameter keys. |
| `too_complex` | The statement is over 20,000 characters, or nesting is too deep. A raw paren-depth pre-check (`MAX_RAW_PAREN_DEPTH = 20`) rejects obviously deep nesting *before* parsing, because sqlglot's recursive-descent parser can exhaust Python's recursion limit on deeply nested input; parsing and SQL regeneration are also wrapped so a `RecursionError` becomes this same code rather than an uncaught crash. |

A corpus of 41 allowed and 80 rejected statements lives in `tests/fixtures/sql/{allowed,rejected}.json`
(`tests/unit/db_gateway/test_validator.py`), covering every category in the acceptance criteria:
stacked queries, comment and dollar-quoting tricks, `SELECT INTO`, locking clauses, data-modifying
CTEs, `COPY`/`DO`/`SET`/`EXPLAIN`, quoted and mixed-case denied functions, system catalogs, and
schema-qualified/subquery tables outside the allow-list.

## Execution limits (R7)

`PostgresConnector.run_read(sql, limits)` (`core/connectors/postgres/connector.py`), in order:
1. `EXPLAIN (FORMAT JSON)` the normalized statement with its bound parameters (no `ANALYZE`:
   nothing executes yet). If the plan's total cost exceeds `limits.max_plan_cost` or its
   estimated rows exceed `limits.max_plan_rows`, raises `QueryTooExpensive`
   (`core.connectors.base`) before running anything.
2. Executes through a named (server-side) cursor inside the connection's read-only transaction,
   fetches at most `max_rows + 1` rows, then closes the cursor. More than `max_rows` rows present
   sets `truncated = true` and drops the extra row.
3. A client-side `asyncio.wait_for` watchdog (the configured `statement_timeout_ms` plus 2s of
   slack) races the server's own `statement_timeout`; either one raises `QueryTimeout`. The
   connection returns to the pool afterwards — a timed-out query does not poison the pool.

`ResultSet` values are made JSON-safe by `core/connectors/postgres/serialize.py`: timestamps as
ISO strings, `Decimal`/`UUID` as strings, `bytea` as `{"$bytes": <length>}` (content omitted),
text over 10,000 characters cut with a per-column `truncated` flag, arrays and `jsonb` preserved
(including special values nested inside a `jsonb` document).

## Pooling and session safety (R5)

`core/connectors/postgres/pool.py`'s `PoolRegistry` keeps one `psycopg_pool.AsyncConnectionPool`
per `(connection_id, login)` ("read" or "write"), built lazily on first use: `max_size` from
`DB_POOL_MAX` (default 5), idle connections closed after 300s, a `configure` callback setting
`default_transaction_read_only`, `statement_timeout` (`DB_STATEMENT_TIMEOUT_MS`) and
`idle_in_transaction_session_timeout` (30s) on every new connection, `application_name =
'datapilot'`. A caller that waits more than 10s for a connection gets `PoolTimeout`
(`core.connectors.base`; the API maps this to `503 upstream_unavailable`).

## Network safety (R3)

`core/connectors/postgres/network.py`'s `resolve_and_validate_host(host, port)` resolves `host`,
validates **every** returned address, and returns ONE validated IP literal. The connector then
connects using that IP as libpq's `hostaddr`, keeping `host` only for TLS verification. Because
the driver never re-resolves `host` for the actual network connection when `hostaddr` is given, a
DNS change between the check and the connect (rebinding) cannot bypass the check — there is
exactly one resolution, and its result is what gets dialed.

Always blocked, in every environment: link-local addresses (`169.254.0.0/16`, including the
`169.254.169.254` cloud-metadata address, and `fe80::/10`), the AWS IMDSv6 address
(`fd00:ec2::254`), the unspecified address, and multicast addresses. Additionally blocked only
when `APP_ENV=prod` (unless `ALLOW_PRIVATE_HOSTS=true`): private ranges (`10.0.0.0/8`,
`172.16.0.0/12`, `192.168.0.0/16`), loopback (`127.0.0.0/8`, `::1`), carrier-grade NAT
(`100.64.0.0/10`) and IPv6 unique-local (`fc00::/7`). A blocked host raises `HostNotAllowed`,
which the API maps to `422 policy_blocked` / `host_not_allowed`. If *any* resolved address is
blocked, the whole host is rejected (fail closed), even if another address would have been fine.

## Schema snapshot format (R8)

`Connector.introspect()` returns a `SchemaSnapshot` (`core.connectors.base`), version 1:

```python
class SchemaSnapshot:
    version: Literal[1]
    schemas: tuple[str, ...]
    tables: tuple[TableSnapshot, ...]
    enum_types: tuple[EnumTypeSnapshot, ...]
```

Each `TableSnapshot` holds `schema_name`, `name`, `kind` (`table` | `partitioned_table` | `view` |
`materialized_view`), `columns` (name, data type, nullable, has_default, is_identity,
is_generated, comment), `primary_key`, `foreign_keys` (columns, the referenced schema/table/
columns and `on_delete`: `no_action`, `restrict`, `cascade`, `set_null`, `set_default`, or null for
snapshots taken before the field existed), `unique_constraints`, `indexes` (columns, is_unique), `check_constraints` (expression
text), `estimated_row_count` (`pg_class.reltuples`) and a `comment`. `EnumTypeSnapshot` holds
`schema_name`, `name` and `labels` in declaration order.

Only objects the read login can `SELECT` appear (`has_table_privilege`-gated in the introspection
SQL itself); `SchemaSnapshot.allowed_tables` is the `{"schema.table", ...}` set the validator's
`allowed_tables` argument comes from. Introspection queries are trusted, internal `pg_catalog`/
`information_schema` SQL built by the connector itself — a different path from user-supplied SQL,
which is never allowed to reference those schemas directly (R6.4).

`core.db_gateway.gateway.compute_content_hash` hashes the canonical (`sort_keys=True`) JSON of the
snapshot with sha256; `create_schema_snapshot` stores a new `schema_snapshots` row only when the
hash differs from the latest one for that connection, so re-running with no schema change returns
the same row.

## Writes through the gateway (SPEC-022)
Single-table `INSERT`, `UPDATE` and `DELETE` go through `validate_write`. `DELETE` is accepted only
when the caller passes `allow_delete=True` (the MCP path); it needs a `WHERE` (`unbounded_delete`
otherwise). Agent workflows never pass it, so they still block `DELETE`. Preview shows the rows that
would be deleted, and the internal write record (`undo_log`) keeps each deleted row's full
`before` image (there is no undo, ADR-022). Rows removed by `ON DELETE CASCADE`/`SET NULL`/
`SET DEFAULT` are not captured (the tool's effects list them in `cascades_to`; `on_delete` in the
snapshot is how the cascade targets are found; an unknown rule is not reported).
`INSERT ... ON CONFLICT` and an `UPDATE` that assigns a primary-key column are rejected
(`forbidden_statement`): the write record is keyed by primary key from a before-image, and neither
has one for the row it overwrites. As a
backstop, the connector fails closed if an `UPDATE` returns a row its before-image did not capture.

The preview/apply conflict check compares a fingerprint (`write_fingerprint`,
`core/connectors/postgres/writes.py`). `UPDATE`/`DELETE` hash the set of primary keys; `INSERT` hashes
the values of the columns the statement names, because the preview's rolled-back insert still consumes
a sequence value (see ADR-021). For `INSERT ... VALUES`, a named column computed at run time
(`DEFAULT`, `now()`, `gen_random_uuid()`, ...) is left out, since it differs between preview and apply.

## See also
`docs/architecture/security.md` (guardrail layers), `docs/architecture/secrets.md` (the secrets
store connections use), `docs/runbooks/connect-a-database.md` (creating safe roles),
`docs/api/endpoints/connections.md` (the HTTP contract).
