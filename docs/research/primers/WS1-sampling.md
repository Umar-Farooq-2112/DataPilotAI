---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: Plain-language primer on WS1 (profiling and sampling) before any WS1 code changes.
---
# WS1 primer: profiling and sampling

## Why this workstream exists
`core/analyzer/queries.py`'s `BoundedQueryBuilder` already switches a table over to
`TABLESAMPLE BERNOULLI(p)` once its estimated row count exceeds `ANALYZER_FULL_SCAN_MAX_ROWS`, and
tags every result from it `approximate`. WS1 measures how good that switch actually is - how wrong
the sampled numbers get, and whether anything downstream (a `unique` or `allowed_values` rule, a
relationship's overlap check) is silently treating an approximate number as if it were exact.

## The three ideas you need

**1. Distinct-value estimation from a sample is provably hard, not just imprecise.**
It's tempting to think a 10% sample gives you a number "roughly 10x too low" that you can just
scale up. Haas et al. (1995) show no single classical estimator is best across all real
distributions, and Charikar et al. (2000) prove something stronger: *no* estimator reading only a
fraction `r` of `n` rows can guarantee low error on all data - the worst-case error is at least on
the order of `sqrt(n/r)`, a hard mathematical floor, not a limitation of any one algorithm.

**2. A sample can disprove a closed-set/uniqueness claim, but can never fully prove one.**
If a sample of 10,000 rows contains the same value twice, the column is definitely not unique - no
further checking needed. But if the sample shows no duplicates, that's weak evidence at best; the
one duplicate pair could easily sit outside the 10,000 rows sampled. This asymmetry (sampling is
good at falsification, bad at confirmation) is exactly why `RESEARCH_PLAN.md`'s WS1 question asks
"can a sample prove uniqueness? It cannot; it can only disprove" - and is also why `evaluate_unique`
already treats `violations > 0` as a hard reject regardless of support, rather than needing a
separate "did we sample enough" judgment call.

**3. HyperLogLog trades the sample-size-vs-accuracy tradeoff for a memory-vs-accuracy one.**
Row sampling isn't the only approach to cardinality estimation - Flajolet et al.'s HyperLogLog
(2007) scans the full data once but keeps only a tiny fixed-size sketch (kilobytes, not rows),
getting ~2% error at any scale. It's not something Datapilot currently uses (not a Postgres
built-in; it's a contrib extension outside the stack list), but it's the standard reference point
for "what would a fundamentally different estimation strategy look like."

## What WS1 actually delivers
1. Estimation error of the current `TABLESAMPLE`-based distinct-count approach vs. the exact value,
   measured on large tables in the dev databases (where an exact count is still affordable to run
   once, for comparison).
2. False-positive rate of `unique`/`allowed_values` rule candidates under sampling vs. a full scan
   on the same tables - does approximate profiling ever let through a rule that a full scan would
   have rejected?
3. A check of what Postgres already tracks for free: does `pg_stats`'s own `n_distinct` estimate
   (populated by `ANALYZE`, no query cost at read time) already beat, match, or lag behind
   `BoundedQueryBuilder`'s own sampled estimate on the same column?
4. Error bars (not just point estimates) attached to estimated counts surfaced anywhere a reviewer
   or the LLM sees them, if the above shows the current estimate is noisy enough to warrant it.

## Common misconceptions
- "A bigger sample always closes the gap." Charikar et al.'s lower bound says the achievable error
  only shrinks as `sqrt(r/n)` - doubling the sample size does not halve the error, and no sample
  short of reading nearly the whole table removes the floor entirely.
- "If the sample shows no violations, the rule is safe to confirm." Per idea 2, that's backwards:
  absence of violations in a sample is the *weak* direction of evidence. The current miners already
  get this right structurally (reject-on-violation, never confirm-on-silence-alone) - WS1's job is
  to check whether that structural correctness still holds up with real error rates, not to assume
  it from the code's shape alone.
- "Postgres's own `ANALYZE` statistics are already precise, so sampling our own is redundant work."
  `pg_stats` estimates are themselves sample-based (not exact), and its sample may be stale (only
  refreshed on `ANALYZE`/autovacuum) or sized for query planning, not profiling accuracy - WS1
  treats "is `pg_stats` good enough to skip our own sampling" as a question to measure, not assume
  either way.

## Scope note (before any implementation)
Measuring estimation error against an exact count (item 1) means running a real full scan on large
dev-database tables for comparison - a one-time cost, bounded to dev databases only, but still a
real query against live Postgres worth confirming before running, the same discipline as WS0's
`--confirm` gate for LLM spend (this is compute/IO cost, not LLM cost, but the same "ask before
spending" principle applies). This primer and the verified paper notes are intentionally as far as
WS1 went without the owner present to confirm that cost.

**Decision (owner-delegated, 2026-12-08):** Pagila (dev) has no table anywhere near
`ANALYZER_FULL_SCAN_MAX_ROWS` (1,000,000), so `TABLESAMPLE` never actually fires there today - the
eval overrides `ANALYZER_FULL_SCAN_MAX_ROWS` to a small value *for the eval process only* (an
environment variable read by `core.common.settings`, never the shipped default) so sampling is
forced on Pagila's largest tables, comparing the forced-sampled estimate against a true full scan on
the same (small enough to afford exactly) table, plus `pg_stats.n_distinct`. Zero LLM cost, local
compute/IO only - no further owner confirmation needed for this specific run.
