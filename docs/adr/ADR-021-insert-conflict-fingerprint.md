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

For `INSERT ... VALUES`, only the named columns whose value is a placeholder or a literal (optionally
cast or negated) in every row are hashed. A named column given `DEFAULT`, `now()`/`CURRENT_TIMESTAMP`,
`gen_random_uuid()` or any other expression differs between preview and apply, so hashing it would
conflict forever. `INSERT ... SELECT` keeps every named column, because its values come from the
source rows the check is meant to watch. Unquoted column names are lower-cased to match the keys
Postgres returns.

## Consequences
- Inserts into tables with sequence keys apply after one approval.
- Still detected: an `INSERT ... SELECT` whose source rows changed between preview and apply, because
  the inserted values change.
- Given up: a change in values the statement does not name (column defaults, generated columns,
  triggers) between preview and apply is not detected, and neither is a change in a named column
  computed at run time.
- Still not handled: an `INSERT` whose named columns are all computed at run time, or one with no
  column list that relies on a generated key, falls back to hashing every returned column and so
  conflicts; name the columns explicitly to avoid it.

## Alternatives considered
- **Keep primary-key hashing.** Broken for sequence keys, as above.
- **Reset the sequence after preview.** Races with other writers and needs more privileges.
- **Skip the conflict check for inserts.** Loses the `INSERT ... SELECT` protection.

**Reversal criteria:** a reported case where a default or generated value changed between preview and
apply and mattered.
