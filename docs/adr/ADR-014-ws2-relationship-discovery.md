---
status: proposed
owner: research
last_reviewed: 2026-12-08
purpose: Decision record for WS2 (relationship discovery), backed by a real measured baseline on Pagila, implemented and re-measured in the same session.
---
# ADR-014: WS2 relationship discovery - three targeted fixes, not a heavier technique, pending test-split confirmation

**Status:** proposed (owner unavailable at time of writing - provisional, flagged for review)
**Date:** 2026-12-08
**Update (same day):** the three fixes below were implemented and re-measured against Pagila
(`tests/evals/reports/ws2-relationships-pagila-fixed.json`) before this ADR was finalized -
**precision 0.83 [0.71, 0.93], recall 0.97 [0.92, 1.0], F1 0.90**, up from 0.82/0.89/0.85. The
"Result" and the three bullet failure descriptions below are the **pre-fix** baseline that
motivated the decision; see "Result after the fix" for what was actually found on re-measurement,
including two corrections to the original diagnosis.
**Decided in:** (draft SPEC to follow)

## Context
`core/analyzer/relationships.py` infers foreign keys via name-pattern matching + type
compatibility, verified by a bounded overlap query (`overlap >= 0.99`, parent unique, child
`>= 100` non-null rows), `confidence = overlap * min(1, support/1000)`. The plan's hypothesized
concern was that coincidentally-overlapping surrogate integer keys (two unrelated `id` columns
both running 1..N) would produce false positives.

A real baseline was run (`tools/kb_eval/relationship_eval.py`, deterministic, no LLM, zero cost)
against Pagila with every declared FK hidden from the inference mechanism, scored against the 36
real declared FKs (introspected directly from `information_schema`, not invented):
`tests/evals/reports/ws2-relationships-pagila.json`.

**Result:** precision 0.82 (95% CI [0.69, 0.92]), recall 0.89 (95% CI [0.78, 0.97]), F1 0.85.
32 true positives, 7 false positives, 4 false negatives, out of 36 expected + 39 predicted.

**The hypothesized failure mode (surrogate-key coincidental overlap) was not observed** on
Pagila - a genuine negative result, not a gap in testing (every candidate the rule considered was
inspected). What was observed instead:

- **False negatives (4):** `film.original_language_id -> language.language_id` was missed because
  `candidates_inferred` requires the column name to *exactly equal* `f"{parent}_id"`
  (`language_id`), not merely end with it - `original_language_id` fails an exact-equality check
  it should pass under a suffix match. `staff.address_id`, `staff.store_id`,
  `store.address_id` were missed because `staff` and `store` are tiny reference tables (a handful
  of rows) and fail the flat `MIN_CHILD_SUPPORT = 100` floor outright, regardless of overlap
  quality.
- **False positives (7):** `actor_info.actor_id -> actor.actor_id` is a real false positive -
  `actor_info` is a **view**, not a base table (confirmed via
  `information_schema.tables.table_type`), and the candidate generator does not distinguish
  views from tables. The other 6 (`payment`/`payment_p2022_07` against `customer`/`rental`/
  `staff`) are **not** analyzer errors: confirmed by direct re-query that these two base tables
  genuinely have no declared FK constraint in this copy of Pagila, while the inferred relationship
  is semantically correct - the analyzer recovered a real relationship the schema simply didn't
  declare. Counted as a false positive by the strict declared-FK ground truth, but not a defect.

## Decision
Do **not** adopt a heavier technique (Rostin 2009's learned classifier, Auto-BI's global
k-MCA step) on the strength of this one result - there is no evidence yet that the problem they
solve (coincidental surrogate-key overlap, or global join-graph inconsistency) actually occurs
here. Instead, fix the three specific, precisely diagnosed defects found:

1. Exclude views from `candidates_inferred`'s table universe (check `relkind`/`table_type` during
   introspection, or filter in the candidate generator) - fixes the `actor_info` false positive
   at its root.
2. Change the naming-pattern match from exact equality to allow a `..._<parent>_id` /
   `..._<parent_pk>` suffix, not only an exact `f"{parent}_id"` match - fixes the
   `original_language_id` false negative.
3. Replace the flat `MIN_CHILD_SUPPORT = 100` floor with a rule that does not categorically
   exclude small reference tables (e.g. a lower floor applied together with the existing overlap
   and parent-uniqueness checks, since those already guard against coincidental matches on small
   data) - fixes the `staff`/`store` false negatives.

This keeps the system's current, already-auditable formula and fixes what was actually measured,
rather than replacing a working mechanism with unproven complexity. Keep the richer literature
(Rostin, Zhang, Auto-BI, SPIDER, BINDER - all verified in `docs/research/papers/`) as the next
things to reach for *if* the test-split run (Chinook, airlines, touched once after this fix is
implemented) surfaces the coincidental-overlap problem or composite-key misses they address.

## Result after the fix
Implemented and re-measured the same day (`tests/evals/reports/ws2-relationships-pagila-fixed.
json`): precision 0.83 [0.71, 0.93], recall 0.97 [0.92, 1.0], F1 0.90, 35 true positives, 7 false
positives, 1 false negative (was 32/7/4). Two corrections to the pre-fix diagnosis, found only by
re-measuring rather than assuming the fix worked as hypothesized:

- **The `actor_info` and `staff`/`store` fixes worked exactly as diagnosed** - confirmed gone from
  the output, and confirmed by the `test_candidates_inferred_excludes_views` and
  `test_evaluate_inferred_allows_below_floor_support_at_perfect_overlap` unit tests.
- **`original_language_id` is still missed, for a different reason than originally diagnosed.**
  The suffix-match fix does make it a candidate now (confirmed independently by the
  `test_candidates_inferred_matches_suffix_pattern` unit test, which checks candidate generation
  in isolation). But `film.original_language_id` is **100% NULL** in this Pagila data (0 of 1000
  rows, confirmed by direct query) - no overlap-based verification method can confirm a
  relationship with zero non-null values to check, regardless of naming. This is correct,
  conservative behavior (refusing to claim a relationship from zero evidence), not a remaining
  defect - and a genuinely different finding than the "exact-match naming" theory this ADR
  started with.
- **A new true relationship appeared that was not in the original ground truth-adjacent false
  positives**: `store.manager_staff_id -> staff.staff_id`, enabled by the same suffix-match fix.
  Confirmed by direct query that `store` has no declared FK constraint on this column in this
  database copy, same "undeclared but plausible" category as the `payment`/`payment_p2022_07`
  false positives already noted - not a new defect, just the same phenomenon recurring.
- Net: of the 7 remaining "false positives," all 7 are now confirmed undeclared-but-plausible
  relationships, zero are confirmed model errors (the one real error, `actor_info`, is fixed).

## Consequences
- Easier: three small, independently testable fixes, each traceable to one specific measured
  failure, rather than a new scoring model to validate and maintain.
- Harder: composite (multi-column) FK discovery is still entirely out of scope (Zhang 2010's
  problem) - `core/analyzer/relationships.py` stays single-column-only after this ADR; that gap is
  explicitly deferred, not silently dropped, pending evidence it matters for the connected
  databases this product actually targets.
- Must watch: the "no surrogate-collision false positive on Pagila" result does not generalize to
  Chinook or airlines automatically - the test-split run after implementation is not optional.
- Must watch: fix 3 (loosening the support floor) must not reopen the exact coincidental-overlap
  problem the floor exists for - the eval after the fix must specifically re-check that no new
  false positive appears on small tables because of it.

## Alternatives considered
- **Rostin 2009's learned classifier over richer pairwise features.** Rejected for now: no
  evidence from this baseline that the single-formula rule's false positives stem from feature
  poverty rather than the three specific bugs found; revisit if the test split shows otherwise.
- **Auto-BI's global k-MCA consistency step.** Rejected for now, same reason, plus Auto-BI's own
  domain (BI/star schemas) does not obviously transfer to Pagila's OLTP shape - adopting it
  without evidence it's needed here would be exactly the "fancier technique with no measurement"
  pattern the research track exists to avoid.
- **LLM adjudication of ambiguous candidates.** Rejected for now: all 7 false positives and 4
  false negatives here have a precise, deterministic root cause; an LLM call would not have fixed
  any of them more reliably or more cheaply than the targeted code fixes above.
- **Exhaustive IND discovery (SPIDER/BINDER) replacing the name-pattern pre-filter.** Deferred,
  not rejected: worth it only if the test split shows the naming pre-filter itself (as opposed to
  the exact-match bug fixed here) is missing real relationships with no name correspondence at
  all - observed on the airlines test split below; see "Airlines (test split) result" for the
  concrete case.

## Airlines (test split) result
Command: `python -m tools.kb_eval.relationship_eval --connection-id <id> --tenant-id <id>
--ground-truth tests/evals/fixtures/airlines_ground_truth.json --label airlines`, run 2026-12-08
against the real airlines database (bookings schema, largest table `ticket_flights` ~1.05M rows).
Report: `tests/evals/reports/ws2-relationships-airlines.json`.

- **Precision 1.0** `[1.0, 1.0]`, **recall 0.571** `[0.143, 0.857]`, **F1 0.727**, 0 false
  positives, 4/7 declared FKs recovered.
- **The 3 misses are all a naming-pattern scope limit, not a new defect**: `flights
  (arrival_airport)/(departure_airport) -> airports_data(airport_code)` have no name
  correspondence at all between child and parent column (`arrival_airport`/`departure_airport`
  vs. `airport_code`) - outside what a name-pattern miner can ever find by design. `tickets
  (book_ref) -> bookings(book_ref)` has an exact name match but not the `_id`/`_<parent>` suffix
  shape `candidates_inferred` looks for (`book_ref` doesn't end in `_id`) - a real, specific gap
  in the suffix-matching patterns (not the exact-match bug fixed earlier), left as a candidate
  upgrade rather than fixed here, since fixing it (matching on`_ref` too, or any non-`_id`
  convention) risks reopening the coincidental-overlap problem the naming pre-filter exists to
  avoid, and needs its own measured check before widening.
- **Two real, previously-latent production bugs found while running this, both fixed and
  regression-tested, independent of the ADR's own three fixes**: (1) `tools/kb_eval/
  relationship_eval.py` passed `row_estimates={}` to `mine_inferred_relationships`, so
  `BoundedQueryBuilder.plan()` always saw `estimated_rows=0` and never applied `TABLESAMPLE` -
  harmless on small dev databases, but on airlines' ~1.05M-row table the resulting full-scan
  overlap-check query exceeded the gateway's plan-cost cap and crashed the whole relationships
  step; fixed by populating `row_estimates` from the schema snapshot's own
  `TableSnapshot.estimated_row_count`. (2) Once sampling was correctly triggered,
  `build_overlap_query` was found to compose an invalid SQL alias order
  (`TABLESAMPLE BERNOULLI(p) AS c` instead of Postgres's required `AS c TABLESAMPLE
  BERNOULLI(p)`), rejected by the SQL validator's parser - latent since no prior run had ever
  actually exercised a sampled table through this query. Fixed via `TableSamplingPlan
  .aliased_source_sql()`. Both fixes also made `mine_inferred_relationships` fail closed per
  candidate (skip, don't crash the whole step) on a `QueryTooExpensive` it can't avoid entirely
  (e.g. two large tables neither of which crosses the full-scan threshold alone).
- WS2 is now closed out on all three target databases (Pagila dev, Chinook test, airlines test).
