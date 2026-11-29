---
status: approved
owner: architecture
last_reviewed: 2026-11-30
purpose: Record the exactly-once mechanism for applying a write to a customer database.
---
# ADR-011: exactly-once mechanism for customer-database writes

**Status:** accepted · **Date:** 2026-11-30
**Decided in:** SPEC-009

## Context
SPEC-007's generic `ctx.side_effect` makes any *platform-database* effect exactly-once by writing
a `started`/`done` marker row in the same database the effect itself touches, so marker and
effect are never out of sync. A customer-database write cannot use that trick directly: the
marker row lives in the platform database, the write happens in a different database entirely, so
there is no single transaction that can make "the write committed" and "the marker says done"
atomic with each other. If the worker dies between the customer `COMMIT` and marking the platform
side effect `done`, a naive retry would re-run the statement and write the row twice.

Two mechanisms were considered to close that gap: a marker *in the customer database itself*
(an extra row or table the agent's connection also writes to, inside the same transaction as the
real write), or asking Postgres directly, after the fact, whether a specific transaction
committed.

## Decision
Use PostgreSQL's transaction-id visibility function, **not** an extra marker row in the customer
database:
1. Inside the write's own transaction, read `pg_current_xact_id()` (an `xid8`, stable across the
   transaction's lifetime) right after executing the statement.
2. **Before** committing that transaction, write the `undo_log` rows and update the platform
   `side_effects` row to `{phase: "committing", xid8, connection_id}` — in the platform database,
   in its own immediately-committed transaction (mirroring SPEC-007's `started` marker).
3. Commit the customer transaction.
4. If a later attempt finds that `side_effects` row still `started` with phase `committing`, it
   asks the customer database `SELECT pg_xact_status(:xid8)`: `committed` -> the write happened,
   keep the undo rows, mark `done`, never re-run the statement; `aborted` -> it never happened,
   delete the pending undo rows and re-run from preview; `in progress` -> wait up to 10s and ask
   again; `NULL` (the server no longer remembers, usually because of autovacuum) -> `Unknown`,
   fail the step with `side_effect_unknown` and never repeat the write automatically.

This needs PostgreSQL 13+ (`pg_xact_status`/`xid8`); the connection test and `preview_write` both
refuse older servers with `write_support`.

## Consequences
- No change to the customer's schema and no extra row the agent's own statement has to carry —
  `pg_xact_status` is a read against Postgres's own transaction commit log, not data the platform
  owns inside the customer database.
- Reconciliation needs a second round-trip to the customer database (to call `pg_xact_status`),
  only on the crash-recovery path, never on the common case.
- `pg_xact_status` can return `NULL` once the server has forgotten the transaction (vacuumed
  past the relevant horizon); this is treated as `Unknown` and fails closed rather than ever
  guessing. In practice the window between "commit" and "the retry's reconciliation check" is
  seconds, far short of anything autovacuum would need to forget.
- This is PostgreSQL-specific; a future non-Postgres connector (v2) needs its own equivalent
  mechanism (e.g. a two-phase commit prepare/resolve, where the engine supports it) rather than
  reusing this one verbatim.

## Alternatives considered
- **A marker row/table inside the customer database**, written in the same transaction as the
  write and checked on retry: rejected — it requires `CREATE TABLE` rights on a schema the
  platform does not own (and may not be allowed to modify at all), pollutes the customer's own
  data with platform bookkeeping, and still needs its own garbage collection.
- **Best-effort retry with no reconciliation** (just re-run and accept occasional duplicates):
  rejected outright — a duplicated `UPDATE`/`INSERT` on customer data is exactly the failure mode
  this spec exists to prevent; "fail closed" (R12/hard rules) means an unresolvable state must
  block, never silently repeat.
- **Two-phase commit (`PREPARE TRANSACTION`) across the platform and customer databases:**
  rejected for v1 — it requires enabling `max_prepared_transactions` on every customer database
  we connect to (an operational ask most customers would refuse) for a guarantee `pg_xact_status`
  already gives us without it.
