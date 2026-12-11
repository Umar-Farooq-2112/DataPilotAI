---
status: draft
owner: core/connectors
last_reviewed: 2026-12-11
purpose: Decision record for why an INSERT's preview/apply conflict check hashes the named-column values and not the generated primary keys.
---
# ADR-021: INSERT conflict fingerprint hashes the values the statement names

**Status:** accepted (owner, 2026-12-11)
**Date:** 2026-12-11
**Decided in:** SPEC-022 R11

## Context
Before applying a write, the platform compares a fingerprint from the preview with one from the
apply (`write_fingerprint`, `core/connectors/postgres/writes.py`). It hashed the primary keys of the
affected rows. The preview runs the statement and rolls it back, but a rolled-back `INSERT` still
consumes a sequence value. So for a table with a database-generated key, preview and apply always
saw different keys and every approved `INSERT` conflicted forever.

## Decision
For `INSERT` only, hash the values of the columns the statement itself names (its explicit column
list; all columns if none). `UPDATE` and `DELETE` keep the primary-key-set fingerprint. The approval
preview labels a generated key "assigned when applied".

## Consequences
- Inserts into tables with sequence keys apply after one approval.
- Still detected: an `INSERT ... SELECT` whose source rows changed between preview and apply, because
  the inserted values change.
- Given up: a change in values the statement does not name (column defaults, generated columns,
  triggers) between preview and apply is not detected.

## Alternatives considered
- **Keep primary-key hashing.** Broken for sequence keys, as above.
- **Reset the sequence after preview.** Races with other writers and needs more privileges.
- **Skip the conflict check for inserts.** Loses the `INSERT ... SELECT` protection.

**Reversal criteria:** a reported case where a default or generated value changed between preview and
apply and mattered.
