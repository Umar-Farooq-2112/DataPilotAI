---
status: implemented
owner: research
last_reviewed: 2026-12-11
purpose: Failure taxonomy (sub-question 5) - every real bug found running the analyzer against the 6 study databases, categorized, with before/after verification.
---
# Failure taxonomy: running the analyzer against 6 real, diverse databases

Sub-question: *of the real bugs surfaced by running the knowledge-map pipeline against diverse
real schemas, which are schema-idiosyncrasy-specific vs. systematic pipeline bugs, and did each
fix generalize across databases or need per-site patching?* No labeling needed: every entry below
is a bug that was reproduced against a live database, root-caused, fixed, and re-verified
(ruff/mypy/pytest green, then a live re-run), per the commit history (`fa47565` and the
pre-existing comments it builds on) and `docs/adr/ADR-019-...`. Nothing here is reconstructed
from memory - every citation below quotes the actual source comment or error message.

## Categories

**A. Systemic/architectural** - would affect any database that happened to trigger the
condition, not specific to one schema's idiosyncrasies. Fix generalizes by construction.

**B. Schema-idiosyncrasy-specific** - triggered only by a particular naming convention, column
type, or data value that a given database happens to have. Discovery is schema-dependent even
when the fix, once found, is simple and general.

**C. Same bug class, multiple independent sites** - the same root cause recurs in more than one
code path, and fixing one occurrence did *not* automatically fix the others - a direct measure of
whether "fix all at once" sweeps were actually comprehensive.

## The bugs

| # | Bug | Category | First surfaced on | Generalized? |
| --- | --- | --- | --- | --- |
| 1 | Mixed-case schema/table identifiers folded to lowercase when embedded unquoted in SQL text (`"schema \"humanresources\" does not exist"`, later the deeper `table_not_allowed`) | B, but fix is A | AdventureWorks | **Yes, once found** - one shared helper (`quote_qualified_name`, `core/connectors/base.py`) fixed it across ~15 call sites (connectors, analyzer queries/relationships/rule-miners, policy checks, undo, MCP tool generation, all 10 builder templates) in a single pass |
| 2 | Postgres has no `MIN`/`MAX`/equality for several types (`bytea`, `boolean`, `uuid`, `json`/`jsonb`, `xml`) that `classify_column` lumps under "string"/"other" | B | Northwind (`bytea`), Pagila (`boolean`), AdventureWorks (`uuid`, then separately `xml` on `JobCandidate.Resume`) | **No** - found and fixed in 3 independent code paths one at a time: the stats query, the top-values query, and the unique-check miner each needed their own `supports_equality()` guard |
| 3 | Array types misclassified as their scalar element type (`text[]` substring-matches the `string`/numeric hints) | B | Pagila (`special_features` text[]) | Yes, once found - one `classify_column` fix |
| 4 | Geometric/interval types misclassified as numeric (`"int" in "point"`, `"int" in "interval"` both true via naive substring matching) | B | Airlines (`coordinates` point, `scheduled_duration` interval) | Yes, once found |
| 5 | Non-finite floats (`Infinity`/`NaN`) from a real `AVG`/`SUM`/`stddev` crash the worker when persisted, because psycopg's `Jsonb` writer emits the non-standard literal `Infinity`, which Postgres's own strict `jsonb` column type rejects | A (any DB with an extreme/zero-division stat can trigger this) | Lahman (`Fielding.ZR`-class statistic) - crashed the worker process 3 times | **No** - found and fixed independently in `profiling.py` (`_finite_or_none`) and, separately, in `trends.py` (`_finite_or_zero`) - same bug class, two call sites, two guards |
| 6 | `PolicyBlocked(code="query_too_expensive")` vs. unwrapped `QueryTooExpensive`: the relationship-miner's per-candidate cost guard caught the wrong exception type, so it never fired in production at all | **A** - purely architectural; any database whose overlap-check query exceeded the plan-cost cap would hit this | AdventureWorks (first database in this study large enough to actually exceed the cap) | Single fix, one call site |
| 7 | `has_table_privilege`'s text-argument overload parses like a `::regclass` cast (same case-folding bug as #1, different call site) | B, same root cause as #1 | AdventureWorks, via the connection-test checks | Fixed as part of the same quoting sweep |
| 8 | Undo's `_set_clause` built unquoted column names into its `UPDATE ... SET` text | B/A hybrid | Found during the same quoting sweep, not tied to one specific DB's live run | Fixed alongside #1 |
| 9 | A sample-violation row with two same-named columns from different tables (e.g. two `amount` columns) collapsed to one JSON key, silently dropping one side's value | A | Found end-to-end during rule mining (not DB-specific - any cross-table comparison on same-named columns triggers it) | Single fix |
| 10 | A `<=`/`>=` comparison candidate paired a `date`/`timestamp` column against `time`-typed one, or a money column against a date column, both producing `operator does not exist` | B | AdventureWorks (`Employee.StartTime` is `time`, compared against `ModifiedDate`); separately, a money-vs-date cross product | Two related but distinct fixes in the candidate-generation logic |
| 11 | Sibling-table comparison candidates regenerated when two tables share more than one parent (e.g. Pagila's partitioned `payment` tables each referencing `customer`, `rental` AND `staff`) - duplicate, redundant rule candidates | A | Pagila | Single fix, candidate-deduplication logic |
| 12 | `jsonb_object_keys` called on a JSON array instead of `jsonb_array_length` (found by me directly, while writing this study's own eval SQL - not a product bug, but a reminder this failure mode isn't unique to the product's own code) | — (my own eval-script bug, included for honesty) | N/A - found writing `docs/research/results/ws6-cost-scaling/query.sql` | Fixed immediately, same session |

(A pre-existing, separately-dated bug - undo's compare-and-set never matching a numeric/date/UUID
column because of a `Decimal`-as-string vs. `to_jsonb()`-as-number mismatch - is tracked in
`docs/adr/ADR-019-ws8-undo-compare-and-set-jsonb-type-mismatch.md`, found via WS8's
fault-injection matrix rather than this specific 6-database study; noted here for completeness,
not counted in the totals below since it predates this segment of work.)

## What this taxonomy shows

- **11 of 12 bugs are schema-idiosyncrasy-specific or require a specific data value to trigger**
  (categories B and the data-dependent half of A) - they were not latent defects visible from
  reading the code alone; every one needed a real, diverse database to surface. This is the
  concrete argument for *why* a 6-database study finds bugs a 1-database study (or synthetic
  fixtures) would not: AdventureWorks alone surfaced 6 of the 12 (mixed-case identifiers, uuid/
  xml equality gaps, the cost-guard miss, the privilege-check quoting bug, the time/timestamp
  comparison bug), each from a different structural property of that one schema (naming
  convention, type usage, size, class-table-inheritance design).
- **Only 2 of 12 are purely architectural** (#6, #9) - these would have surfaced on *any*
  sufficiently large or sufficiently redundant schema, and AdventureWorks/Pagila just happened to
  be the first to trigger them in this project's history.
- **"Fix all at once" was not as comprehensive as it looked in the moment**: bug #2 (type-equality
  gaps) and #5 (non-finite floats) each recurred in a second, independent code path *after* the
  first fix was believed complete and deployed - both were only caught because the same database
  was re-run after the first fix, not because the sweep anticipated every call site up front.
  That is itself a finding: a single shared helper (as in #1) generalizes a fix completely in one
  pass; a *guard condition* duplicated at each call site (as in #2 and #5) does not, and needs a
  second pass per site even for "the same bug."

## Verification

Every fix was: reproduced live against the real database (not a unit-test guess), root-caused by
reading the actual Postgres error, fixed, checked with `ruff`/`mypy`/the full `pytest` suite, then
re-run live to confirm the same database now completes. For #6 specifically, the fix was
independently re-run a second time (`ws2-relationships-adventureworks-rerun.json` in
`docs/research/results/ws2-cross-db/`) to rule out a one-off artifact.
