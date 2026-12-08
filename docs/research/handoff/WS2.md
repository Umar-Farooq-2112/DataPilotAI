---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS2 handoff note - relationship (foreign key) discovery, three targeted fixes.
---
# WS2 handoff: relationship discovery

## 1. What changed
- `core/analyzer/relationships.py`: `candidates_inferred` now (a) excludes `view`/
  `materialized_view` kinds from both the child and parent side, (b) matches a naming pattern as
  a suffix (e.g. `original_language_id` matches `language`'s `language_id` pattern), rejecting an
  ambiguous suffix match against more than one parent table rather than guessing;
  `evaluate_inferred` now evaluates a below-`MIN_CHILD_SUPPORT` table when its overlap is exactly
  1.0, instead of auto-rejecting on row count alone.
- `tools/kb_eval/relationship_eval.py` (new): scores the inferred-candidate mechanism alone, with
  every declared FK hidden from it, against the connection's real declared FKs - deterministic, no
  LLM, zero cost.
- `tests/evals/fixtures/pagila_ground_truth.json`, `chinook_ground_truth.json`: real declared FKs,
  introspected directly from `information_schema` (not invented).
- `tests/unit/analyzer/test_relationships.py`: 8 new tests, one per fix plus the ambiguity-
  rejection case and the coincidental-surrogate-overlap regression case.

## 2. Why (papers used) and what alternatives were rejected
Five sources verified (`docs/research/papers/`): Rostin 2009 (ML classifier over richer pairwise
features), Zhang 2010 (multi-column/composite FK discovery), Lin 2023/Auto-BI (global schema-
graph consistency via k-MCA), Bauckmann (SPIDER, unary inclusion-dependency discovery - citation
only partially verified, flagged), Papenbrock 2015 (BINDER, n-ary inclusion-dependency
discovery). **Rejected: adopting any of these on the strength of one baseline.** The
hypothesized failure mode they'd address (coincidental surrogate-key overlap producing false
positives) was never observed on Pagila or Chinook - a genuine negative result. What was actually
measured (a view mistaken for a table, an overly strict exact-name match, a flat row-count floor)
was fixed with three small, targeted changes to the existing formula instead. The richer
techniques stay as the next thing to reach for if a database shows the problem they solve -
revisit when there's evidence, not before.

## 3. Results
**Pagila (dev), before fix:** precision 0.82 [0.69, 0.92], recall 0.89 [0.78, 0.97], F1 0.85 (32
TP, 7 FP, 4 FN) - `tests/evals/reports/ws2-relationships-pagila.json`.

**Pagila (dev), after fix:** precision 0.83 [0.71, 0.93], recall 0.97 [0.92, 1.0], F1 0.90 (35 TP,
7 FP, 1 FN) - `tests/evals/reports/ws2-relationships-pagila-fixed.json`.

**What the fix actually did, re-measured (not assumed):**
- The view-exclusion and support-floor fixes worked exactly as diagnosed - confirmed both by the
  live eval and by dedicated unit tests.
- The suffix-match fix for `original_language_id` works at the candidate-generation level
  (confirmed by a unit test isolating that function), but the live eval still misses it, for a
  *different* reason found only by re-measuring: `film.original_language_id` is 100% NULL in this
  Pagila data (0 of 1000 rows, confirmed by direct query) - no overlap-based method can confirm a
  relationship with zero non-null values, regardless of naming. Correct, conservative behavior,
  not a remaining defect.
- The same suffix fix surfaced a new true relationship, `store.manager_staff_id ->
  staff.staff_id`, which has no declared FK constraint in this database copy (confirmed by direct
  query) - same "undeclared but plausible" category as 6 of the original false positives
  (`payment`/`payment_p2022_07`, which lack declared FK constraints for the same reason). Net: all
  7 remaining "false positives" are now confirmed undeclared-but-plausible relationships, zero are
  confirmed model errors.

**Chinook (test, touched once):** precision 1.0 [1.0, 1.0], recall 0.82 [0.55, 1.0], F1 0.90, 0
false positives (9 TP, 0 FP, 2 FN) - `tests/evals/reports/ws2-relationships-chinook.json`. The 2
misses are genuine, different limits, not bugs: `customer.support_rep_id -> employee.employee_id`
has no lexical correspondence to "employee" at all (no pattern-matching approach without semantic
understanding would catch this); `employee.reports_to -> employee.employee_id` is a self-
referential FK, structurally excluded by `candidates_inferred` (child and parent are the same
table) by design, not a bug in this workstream's fixes.

**airlines (test, touched once):** precision 1.0 [1.0, 1.0], recall 0.57 [0.14, 0.86], F1 0.73, 0
false positives (4 TP, 0 FP, 3 FN) - `tests/evals/reports/ws2-relationships-airlines.json`. The
`make seed-large` SQL-restore bug (vendor's dump always targets its own `demo` database, bare
`DROP DATABASE demo` with no `IF EXISTS` fails on a fresh load) was fixed first, separately
(`airlines` now loads for real, 33,121 real flight rows). The 3 misses are a documented
naming-pattern scope limit, not a new defect: `flights(arrival_airport)/(departure_airport) ->
airports_data(airport_code)` have zero lexical correspondence between child and parent column, no
naming-pattern approach can find these; `tickets(book_ref) -> bookings(book_ref)` matches exactly
but not the `_id`/`_<parent>` suffix shape the miner looks for (`book_ref` doesn't end in `_id`) -
a real, specific widening a future variant could make, left open rather than fixed here since it
risks reopening the coincidental-overlap problem the naming pre-filter exists to prevent.

Running this eval surfaced and fixed **two previously-latent production bugs**, independent of
this ADR's own three fixes, both in the real `core/analyzer/relationships.py`/`queries.py` code
paths (not just the eval harness): (1) the eval harness itself passed `row_estimates={}`, so
`BoundedQueryBuilder.plan()` never saw a real row count and `TABLESAMPLE` never actually fired on
any prior run, including the dev-split and Chinook runs above - harmless on small tables, but on
airlines' ~1.05M-row `ticket_flights` the resulting full-scan join exceeded the gateway's
plan-cost cap and crashed the whole relationships step; (2) once sampling correctly triggered, it
surfaced an invalid SQL alias order in `build_overlap_query` (`TABLESAMPLE BERNOULLI(p) AS c`,
which Postgres rejects - the correct order is `AS c TABLESAMPLE BERNOULLI(p)`), latent because no
database large enough to need sampling had ever gone through this query before. Both fixed and
regression-tested (including a test that actually runs the SQL validator's parser, not just a
string match, since a string check alone would not have caught bug 2). `mine_inferred_relationships`
now also fails closed per-candidate on an unavoidable `QueryTooExpensive` (skip that one pair,
don't crash the whole step) rather than losing every other candidate too.

## 4. "Explain it in 2 minutes"
The worry was that two unrelated columns with overlapping ID ranges (like two tables both using
1, 2, 3... as primary keys) would get mistaken for a real relationship. We tested for that
specifically and it never happened - not on Pagila, not on Chinook. What we found instead were
three narrower, more mundane bugs: the code didn't know the difference between a view and a real
table, it required column names to match a pattern exactly instead of allowing a prefix (so
`original_language_id` didn't count as a kind of `language_id`), and it had a blanket rule that
ignored any table with fewer than 100 rows, which broke on small reference tables. We fixed all
three, measured before and after, and found one of our "false positives" was actually a real
relationship the schema just never had a formal constraint for.

## 5. Five likely reviewer questions, with model answers
1. **"How do you know the surrogate-overlap problem doesn't exist, rather than you just didn't
   find it?"** We can't rule it out everywhere - only report it wasn't observed on the two
   databases actually tested, and built a specific regression test (synthetic, two unrelated
   overlapping ID columns) that would fail if the loosened support floor reopened it.
2. **"What did running against airlines actually find that Pagila/Chinook didn't?"** Two
   previously-latent production bugs that only a table large enough to need `TABLESAMPLE` could
   expose: an eval-harness gap that meant sampling had never actually triggered in any prior run,
   and an invalid SQL alias order that was only reachable once sampling did trigger. Neither was
   visible on Pagila or Chinook, both too small to cross the sampling threshold.
3. **"Isn't `store.manager_staff_id` actually a new false positive you're excusing?"** No - it was
   checked, not assumed: `information_schema` confirms `store` has no FK constraint on that
   column in this database copy, and the column and its semantics are real (`store(manager_staff_
   id int) references staff`, just undeclared). Called out explicitly rather than quietly counted
   as a win.
4. **"Why is the ambiguous-suffix-match rule needed at all?"** Without it, `x_sub_unit_id` would
   non-deterministically propose a relationship to whichever of `unit` or `sub_unit` happened to
   be checked by iteration order - a real correctness hazard distinct from the "is this a real
   relationship" question; the fix is to refuse rather than guess.
5. **"What would make you revisit and adopt Rostin 2009 or Auto-BI after all?"** Finding an actual
   surrogate-overlap false positive on a test database, or a composite-key schema where the
   single-column-only approach misses a large fraction of relationships - neither observed yet.

## 6. Three quiz questions for the owner
1. Why is the `store.manager_staff_id` case not counted as a model error, even though it shows up
   under "false positives" in the raw metric?
2. Why does requirement 3 (the loosened support floor) only apply when overlap is *exactly* 1.0,
   not "close to" 1.0?
3. What's the one specific reason `employee.reports_to -> employee.employee_id` can never be
   found by `candidates_inferred` as currently written, regardless of any naming fix?

## 7. "I can't yet explain" checklist
- [ ] Why Auto-BI's arborescence framing (each table has at most one parent) might not apply to
      many-to-many bridge tables like `playlist_track` even if a global-consistency step were
      added later
- [ ] The exact difference between SPIDER's and BINDER's scaling approach (sort-merge vs.
      divide-and-conquer) beyond "BINDER is faster"

## Status
All three databases (Pagila dev, Chinook test, airlines test) are measured and the code is
implemented; WS2 is closed out. Two previously-latent production bugs found while running the
airlines eval are fixed and regression-tested. SPEC-021 stays `draft` only pending your review of
the provisional "keep current, fix 3 bugs" decision in ADR-014 - not because any requirement
remains undone.
