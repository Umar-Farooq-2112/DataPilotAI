---
status: approved
owner: architecture
last_reviewed: 2026-11-28
purpose: Record the decision to use text + CHECK instead of Postgres enum types, and a shared trigger for updated_at.
---
# ADR-012: text + CHECK over enum types; a shared updated_at trigger

**Status:** accepted · **Date:** 2026-11-28
**Decided in:** SPEC-002

## Context
Every status and kind column (`agents.status`, `runs.status`, `knowledge_items.kind`, and many
more) needs a closed set of allowed values enforced by the database, not just by application
code. Postgres offers two ways to do this: a native `ENUM` type, or a `text` column with a
`CHECK (col IN (...))` constraint. Separately, every table needs `updated_at` to stay current
even when a row is updated by raw SQL, not only through the ORM.

## Decision
Use `text` with a `CHECK` constraint for every status/kind column, never a Postgres `ENUM` type.
Maintain `updated_at` with one shared trigger function, `set_updated_at()`, attached to every
table that has the column.

## Consequences
- Adding or renaming an allowed value is an ordinary `ALTER TABLE ... DROP CONSTRAINT /
  ADD CONSTRAINT` data migration. A Postgres `ENUM` requires `ALTER TYPE ... ADD VALUE`, which
  cannot run inside a transaction with other DDL in the same migration and cannot remove or
  rename values at all without recreating the type.
- Values read out of the database are plain strings (no special enum adapter needed in
  SQLAlchemy, psycopg or the API layer).
- The tradeoff: Postgres does not reject a value that satisfies the `CHECK` but was never a
  "real" constant in code; this is mitigated by every table's constraint using the same literal
  list that the application's `Literal[...]`/enum type uses, kept in one place per module.
- `updated_at` correctness does not depend on every write path going through the ORM; a one-off
  `psql` `UPDATE` during an incident still bumps it correctly.

## Alternatives considered
- **Postgres `ENUM` types:** rejected for the migration-friction reason above, which matters
  more here than the small storage/comparison advantage enums have over `text`.
- **`updated_at` maintained only by the ORM** (e.g. a SQLAlchemy `onupdate=func.now()`): rejected
  because any write outside the ORM (migrations, manual fixes, a future bulk job in plain SQL)
  would silently skip it.
