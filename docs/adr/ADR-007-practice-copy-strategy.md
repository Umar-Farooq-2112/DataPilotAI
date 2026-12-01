---
status: approved
owner: architecture
last_reviewed: 2026-11-30
purpose: Record the copy strategy for practice runs.
---
# ADR-007: practice copy strategy for databases where we cannot `CREATE DATABASE`

**Status:** accepted · **Date:** 2026-11-30
**Decided in:** SPEC-012

## Context
A practice run needs somewhere to apply a workflow's writes without touching the customer's real
data, and durable enough to span a multi-step engine run (which may suspend, retry across worker
restarts, or take minutes against a large table) rather than a single transaction. Three shapes of
"somewhere" were on the table: a sandbox on the **customer's own server** (a new schema or
database there), a **transactional rollback** around the whole run, or a **scratch database on a
platform-controlled server**, populated from the customer database through the read login.

The platform's db_gateway connects to customer databases with exactly two logins it is handed at
connection-create time (SPEC-005): a read login, and an optional write login. Neither is granted
(nor should the platform ever require) `CREATEDB`/`CREATE SCHEMA` rights on the customer's own
server — asking a customer to grant that is a materially bigger trust ask than "can read my data"
or "can write these specific tables", and many managed Postgres offerings (RDS, Cloud SQL) restrict
or disallow it for non-owner roles entirely.

## Decision
A practice run's copy lives on a **platform-controlled Postgres server**
(`PRACTICE_ADMIN_URL`), reached only through the admin login the platform itself configures (never
a customer credential). `core/practice`:
1. Selects the tables the workflow needs (R3) and generates DDL for them from the latest schema
   snapshot (R4).
2. `CREATE DATABASE dp_practice_<run_id>` on that server (idempotent: drop-then-create, so a
   retried attempt after a worker crash never duplicates or half-populates it, R10/AC9).
3. Streams each table's rows from the source (read login only) into the scratch database with
   `COPY`, bounded by `PRACTICE_MAX_ROWS_PER_TABLE`/`PRACTICE_MAX_ROWS_TOTAL` (R5).
4. Runs the workflow against the scratch database for the rest of the run (R6), with approvals
   auto-granted and notifications captured rather than sent.
5. Drops the scratch database when the run finishes, is cancelled, or fails (R6/R10); a reaper
   sweeps anything left behind by a TTL (`PRACTICE_COPY_TTL_HOURS`).

`deploy/docker-compose.yml` gets a `practice-db` service (Postgres 16, port 5434) for local dev; in
production `PRACTICE_ADMIN_URL` points at a dedicated instance. `docs/architecture/security.md`
documents that practicing an agent copies a bounded sample of the customer's data onto that server.

## Consequences
- The platform never needs `CREATEDB` on a customer server, and never needs write access to
  practice at all beyond the scratch server it already controls.
- Practice copies customer data onto platform infrastructure (a real data-handling fact, not just
  an implementation detail): documented explicitly in `docs/architecture/security.md`, bounded by
  row limits, and never includes the write-login secret (R9, tested).
- The copy is a real (if partial) schema: triggers, functions, views, policies and partitions are
  not reproduced (reported as `not_copied` warnings) and an unsupported column type is copied as
  `text` (`type_downgraded`); a practice run's behavior can diverge from the real database in ways
  those objects would have affected. This is accepted for v1 (documented in "Out of scope").
- A fourth Postgres server to operate (alongside the platform DB, the sample DB and whatever the
  customer connects) — mitigated by the server holding only throwaway, TTL'd databases with no
  durability requirements of its own.

## Alternatives considered
- **A sandbox on the customer's own server** (new schema/database there): rejected — requires
  `CREATEDB`/`CREATE SCHEMA` rights the platform does not ask for and many managed Postgres
  offerings restrict; would also mean practice data lives inside the customer's own infrastructure,
  which the customer would reasonably expect to be asked about separately from "run my agent."
- **A single enclosing transaction, rolled back at the end** (no copy at all): rejected — a durable
  multi-step engine run (SPEC-007) can suspend for a human approval for up to `approval.timeout`
  (days) and survives worker crashes/restarts; nothing can hold one Postgres transaction open across
  that. It would also serialize every practice run against real production rows and risk lock
  contention with the live system it's meant to let a user safely explore.
- **Logical replication / a read replica instead of a copy:** rejected for v1 — still requires
  elevated rights or infrastructure on the customer's side (`CREATE SUBSCRIPTION`/`wal_level`), and
  gives a sandbox that is still read-only unless further forked, which is exactly the "write access"
  problem this spec is avoiding.
