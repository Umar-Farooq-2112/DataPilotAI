---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS2 of the research upgrade track - three targeted, measured fixes to relationship (foreign key) discovery.
---
# SPEC-021: Research WS2 - relationship discovery fixes

**Status:** draft (owner unavailable at time of writing - provisional, flagged for review)
**Depends on:** SPEC-020 (kb_eval harness), SPEC-008 (knowledge map)
**Modules touched:** `core/analyzer/relationships.py`, `core/connectors/postgres/introspection.py`
(if `kind` is not already populated for every table - verify, do not assume), `tools/kb_eval`

Research workstream. Follows `docs/research/RESEARCH_PLAN.md` section 2. Its ADR is
`docs/adr/ADR-014-ws2-relationship-discovery.md`, backed by a real measured baseline:
`tests/evals/reports/ws2-relationships-pagila.json` (precision 0.82 [0.69, 0.92], recall 0.89
[0.78, 0.97], F1 0.85, via `tools/kb_eval/relationship_eval.py`, deterministic, no LLM, zero
cost).

**Status update (2026-12-08):** requirements 1-5 are all now implemented and measured.
Dev split - `tests/evals/reports/ws2-relationships-pagila-fixed.json`: precision 0.83
[0.71, 0.93], recall 0.97 [0.92, 1.0], F1 0.90 (see ADR-014's "Result after the fix" for two
corrections to the original diagnosis found only by re-measuring). Test split (touched once
each, per requirement 5/AC5) - Chinook: `tests/evals/reports/ws2-relationships-chinook.json`,
precision 1.0, recall 0.82 [0.55, 1.0], F1 0.90, 0 false positives. Airlines:
`tests/evals/reports/ws2-relationships-airlines.json`, precision 1.0, recall 0.57 [0.14, 0.86],
F1 0.73, 0 false positives (3 misses are a documented naming-pattern scope limit, not a defect -
see ADR-014's "Airlines (test split) result"). The traceability matrix is updated with all three.
Running the airlines eval also surfaced and fixed 2 previously-latent production bugs in
`core/analyzer/relationships.py`/`core/analyzer/queries.py` (TABLESAMPLE never actually
triggering, then an invalid alias order once it did), both regression-tested - see ADR-014.
This spec stays `draft` pending the owner's review (provisional, written in their absence), not
because any requirement remains undone.

## Goal
Fix the three specific, measured defects in relationship inference - a view mistaken for a
FK-bearing table, an overly strict exact-name match, and a flat row-count floor that excludes
small reference tables - without adopting unproven, heavier techniques the baseline gave no
evidence for needing (ADR-014).

## Behavior
1. A table or materialized view is never treated as a candidate relationship's child or parent -
   only `table` and `partitioned_table` kinds participate in `candidates_inferred`.
2. A child column matches a parent if it equals `f"{parent}_id"`, equals
   `f"{singular(parent)}_id"`, equals the parent's PK column name, **or ends with** one of those
   as a suffix after an underscore (e.g. `original_language_id` matches `language_id`) - as long
   as the match is not ambiguous (more than one parent table would match the same suffix within
   the same schema; an ambiguous match is skipped, not guessed).
3. `MIN_CHILD_SUPPORT` no longer categorically excludes small tables: a child table with fewer
   than 100 non-null values in the candidate column is still evaluated if 100% of its non-null
   values are present in the parent (overlap verification already protects against spurious
   matches; the row-count floor was never shown to add protection beyond what overlap +
   parent-uniqueness already provide, and demonstrably caused real false negatives for `staff`
   and `store`).

## Requirements
1. The system must add a `kind` (or equivalent "is this a real table" predicate) filter to
   `candidates_inferred` excluding `view` and `materialized_view` from both the child and parent
   side.
2. The system must change the naming-pattern match in `candidates_inferred` from exact equality
   to the suffix rule in Behavior item 2, rejecting (not guessing) an ambiguous suffix match
   against more than one parent table.
3. The system must change `evaluate_inferred`'s support check so a table with fewer than
   `MIN_CHILD_SUPPORT` non-null values is evaluated (not auto-rejected) when its overlap is
   exactly 1.0 (100% of its values present in the parent) - still subject to the existing
   parent-uniqueness check; below-floor tables with overlap less than 1.0 remain rejected exactly
   as before (the floor stays for genuinely low-signal cases, it just stops blocking the
   open-and-shut ones).
4. The system must re-run `tools/kb_eval/relationship_eval.py` against Pagila (dev) after each fix
   and confirm: the `actor_info` false positive is gone (requirement 1), the
   `original_language_id` false negative is gone (requirement 2), the `staff`/`store` false
   negatives are gone (requirement 3), and no new false positive appears anywhere in the output
   (specifically: the loosened support floor in requirement 3 must not reintroduce a
   coincidental-overlap false positive - checked explicitly, not assumed).
5. Once the dev-split result is accepted, the system must run `tools/kb_eval/relationship_eval.py`
   once against Chinook and once against airlines (test split, touched once per this reported
   variant) and report precision/recall/F1 with 95% bootstrap CI for each, honestly, including if
   a new failure mode appears that dev-split tuning did not anticipate.

## Contracts
- **Interfaces:** `candidates_inferred(tables, declared)`'s signature is unchanged; its filtering
  and matching logic changes internally. `evaluate_inferred`'s signature is unchanged; its
  support-floor logic changes internally. No API, data model, or workflow-schema change.

## Acceptance criteria
1. Given the Pagila schema with every declared FK hidden, when `relationship_eval.py` runs, then
   `actor_info(actor_id)->actor(actor_id)` does not appear in `predicted`.
2. Given `film.original_language_id` and `language.language_id` as a unit-test fixture (no live
   DB - `candidates_inferred` alone, per `tests/unit/analyzer/test_relationships.py`), then
   `candidates_inferred` proposes it as a candidate via the suffix match. (Not tested at the live
   `relationship_eval.py` level: `film.original_language_id` is 100% NULL in the real Pagila data,
   confirmed by direct query, so no overlap-based method can ever confirm it live regardless of
   this fix - correct, conservative behavior, not a defect to test against.)
3. Given the same input, when it runs, then `staff(address_id)->address(address_id)`,
   `staff(store_id)->store(store_id)`, and `store(address_id)->address(address_id)` all appear in
   `predicted`.
4. Given a synthetic schema with two tables whose integer primary keys happen to overlap (e.g.
   `widgets(id 1..50)` and `gadgets(id 1..200)`, no name correspondence), when the inference
   mechanism runs (unit test, no live DB needed per the existing `tests/unit/analyzer/
   test_relationships.py` pattern), then no relationship is proposed between them - confirms
   requirement 3's loosened floor did not reopen the coincidental-overlap problem.
5. Given Chinook and airlines (test split), when `relationship_eval.py` runs once each, then a
   report is written with precision/recall/F1 and 95% CI, and the traceability matrix
   (`docs/research/RESEARCH_PLAN.md` section 7) is updated with the real numbers from these runs.

## Out of scope
- Composite (multi-column) FK discovery (Zhang 2010) - `core/analyzer/relationships.py` stays
  single-column-only; deferred pending evidence it matters for connected databases.
- A learned classifier (Rostin 2009) or global consistency step (Auto-BI) - explicitly deferred
  per ADR-014 pending test-split evidence they're needed.
- Any change to declared-relationship handling (`declared_relationships`) - only the inferred
  path changes.

## Test plan
- Unit: extend `tests/unit/analyzer/test_relationships.py` with one test per requirement (view
  exclusion, suffix match + ambiguity rejection, loosened floor + the coincidental-overlap
  regression test in AC4) - no live DB needed, matching the existing file's pattern.
- Eval (dev, to tune): `tools/kb_eval/relationship_eval.py --connection-id <pagila> ...` before
  and after, diffed against `tests/evals/reports/ws2-relationships-pagila.json` (the baseline
  already captured).
- Eval (test, touched once): Chinook and airlines, per requirement 5/AC5.

## Docs to update
- `core/analyzer/relationships.py`'s own module docstring and `MIN_CHILD_SUPPORT`'s comment, to
  describe the loosened floor accurately.
- `docs/research/RESEARCH_PLAN.md` section 7 (traceability matrix): WS2 row, once test-split
  numbers exist.
- `docs/research/handoff/WS2.md`: written after the test-split run, per the loop.

## Open questions
- None blocking a draft. The owner's review on return should confirm: (a) the "keep current
  formula, fix three bugs" decision over adopting Rostin/Auto-BI, given this is based on one dev
  database so far; (b) whether the suffix-match rule (requirement 2) is too permissive for some
  schema style not seen in Pagila/Chinook/airlines.
