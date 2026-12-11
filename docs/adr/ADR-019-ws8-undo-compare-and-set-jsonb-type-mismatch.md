---
status: proposed
owner: research
last_reviewed: 2026-12-10
purpose: Decision record for a real production bug found while running WS8's fault-injection matrix for the first time - undo's compare-and-set never actually matched a row with a numeric/date/UUID column.
---
# ADR-019: compare undo's `after` image to the live row via `jsonb_populate_record` + `IS NOT DISTINCT FROM`, never raw `to_jsonb(t) = ...::jsonb`

**Superseded:** user-facing undo removed 2026-12-12 by owner decision (ADR-022).
**Status:** proposed (owner-delegated research-track scope, found and fixed same day per the
established pattern for a real bug found while measuring - same category as ADR-016's `SELECT *`
fix)
**Date:** 2026-12-10
**Decided in:** this ADR (found while running WS8's fault-injection matrix for the first time,
`docs/research/handoff/WS8.md` section 8)

## Context
`core/undo/service.py` restores a row via compare-and-set: before writing, it checks the live row
still matches the `after` image recorded at write time, so undo never overwrites a row someone
else has since changed (ADR-008's whole design). The comparison was
`WHERE {pk} AND to_jsonb(t) = %(after)s::jsonb` - raw JSONB equality between the live row's own
`to_jsonb()` rendering and the stored `after` image.

`core/connectors/postgres/serialize.py`'s `make_row_json_safe` (SPEC-005 R7) converts a `Decimal`
to a `str` before a row value is ever stored as JSON (`isinstance(value, Decimal): return
str(value)`) - needed because `json.dumps` can't serialize a `Decimal` directly. This means a
numeric column's `after` image, as actually stored in `undo_log.after`, holds that column as a
JSON *string* (e.g. `"200.00"`). Postgres's own `to_jsonb(t)` renders the same live column as a
bare JSON *number* (`200.00`). `'{"balance": "200.00"}'::jsonb = '{"balance": 200.00}'::jsonb` is
`false` in Postgres - a string and a number are never equal under JSONB equality, regardless of
their textual similarity.

**Real-run evidence:** WS8's fault-injection matrix boundary (e) (`tests/chaos/
test_fault_injection_matrix.py::test_boundary_e_undo_mid_batch`), run for the first time
2026-12-10 against a real Postgres container: 20 accounts with a `numeric` `balance` column,
`apply_undo` called twice (simulating a crash and retry). Result before this fix: **0 of 20
accounts restored**, with **no exception raised** - every one silently recorded as `'conflict'`
even though nothing had actually changed since the write. This is not a hypothetical: it is what
the existing code did, observed directly, the first time anyone ran it against a real database
with a real numeric column.

## Decision
Decode `entry.after` via `jsonb_populate_record(NULL::{table}, %(after)s::jsonb)` into a record
of the table's own column types (the same technique already used for `entry.before`'s `SET`
clause), then compare the live row to that record **column-by-column with `IS NOT DISTINCT
FROM`**, not `=` and not whole-row/whole-JSONB equality:

- `jsonb_populate_record` casts by each column's real type on both sides of the comparison, so a
  numeric column is compared as `numeric = numeric`, never `text`-vs-`number` through JSONB.
- `IS NOT DISTINCT FROM`, not `=`: a plain row-equality operator (`t = a` as a composite/row
  comparison, or per-column `=`) treats `NULL = NULL` as `NULL` (not `TRUE`) under standard SQL
  semantics - which would silently turn a column that is `NULL` in both the live row and the
  `after` image into a false conflict too, trading the Decimal bug for a NULL bug.
  `IS NOT DISTINCT FROM` is the standard SQL NULL-safe equality operator and treats two NULLs as
  matching, which is the actually-correct semantics here ("nothing has changed" should include
  "still NULL").

Applied identically to `_undo_update` (the `UPDATE ... WHERE` clause) and `_undo_insert` (the
`DELETE ... WHERE` clause for a row that was originally an insert).

## Consequences
- Easier: undo's compare-and-set now actually works for any column type `jsonb_populate_record`
  can cast to, including every type this platform's `make_row_json_safe` already has to
  special-case for JSON serialization (`Decimal`, `datetime`/`date`/`time`, `UUID`) - previously,
  silently broken for all of them, not just `Decimal`.
- Harder to notice if it breaks again: the bug produced zero exceptions and zero visible errors -
  it looked like "the row changed since the write" (a real, expected outcome `undo_status=
  'conflict'` already covers) rather than a defect. Nothing in the existing unit tests
  (`tests/unit/undo/test_service.py`, which mock the connection) caught this, because they never
  exercised a real Postgres `to_jsonb()` call - only an integration-level test against a real
  database (exactly what WS8's fault-injection matrix is) could have found it.
- Must watch: this was found and fixed via WS8's one planted scenario (a `numeric` column, 20
  rows, one crash-and-retry). It is not re-verified against `date`/`UUID` columns specifically,
  though the same root cause (JSON-string vs. JSONB-native-type mismatch) applies to those too per
  `make_row_json_safe`'s own code - worth a follow-up planted case if undo on those column types
  becomes a reported concern.
- Reversal criterion: none anticipated - `IS NOT DISTINCT FROM` plus type-aware casting is strictly
  more correct than the prior raw-JSONB-equality comparison for every case considered (matching
  values, NULL values, and type-mismatched-but-equal-valued columns).

## Alternatives considered
- **Compare via `to_jsonb(jsonb_populate_record(...))` on both sides (round-trip through the same
  stringification), instead of decoding to native types and comparing records.** Not chosen:
  works for the specific `Decimal`-to-string case but doesn't generalize cleanly to every type
  `make_row_json_safe` stringifies, and still inherits whole-row JSONB equality's NULL-handling
  quirks (though Postgres JSONB does treat `null` as matching `null`, unlike SQL row NULLs, so
  this alternative wouldn't have needed the `IS NOT DISTINCT FROM` fix - it was rejected mainly
  for being a less direct fix of the actual root cause: type mismatch, not representation
  mismatch).
- **Keep whole-row comparison (`t = a`) instead of column-by-column `IS NOT DISTINCT FROM`.**
  Rejected: standard SQL row/composite equality treats any NULL-vs-NULL member pair as
  non-matching (yields `NULL`, not `TRUE`), which would silently re-introduce a different false
  "conflict" for any column that is legitimately NULL in both images - the exact category of bug
  this ADR exists to eliminate, not reintroduce in a new shape.
- **Leave it as a known limitation, documented but unfixed.** Rejected: this is not a scoped,
  accepted limitation like `apply_undo`'s own documented "crash between two commits" gap (R8) -
  it is a straightforward correctness defect with no scenario where the old behavior was ever
  the intended one, found by running the one test built specifically to exercise this path for
  real.

## Real-run evidence
`tests/chaos/test_fault_injection_matrix.py::test_boundary_e_undo_mid_batch` - failed before this
fix (0/20 accounts restored, no exception), passed after (`1 passed in 9.17s`, isolated run;
`5 passed in 333.59s` as part of the full WS8 matrix). `tests/unit/undo/test_service.py` (mocked,
pre-existing) still passes unchanged - confirming this fix didn't alter the module's unit-testable
contract, only its real-database SQL. `uv run mypy core/undo/service.py` (strict) and
`uv run ruff check core/undo/service.py` both clean.
