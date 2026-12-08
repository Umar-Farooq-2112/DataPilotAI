---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS1 handoff - first baseline measurement of TABLESAMPLE-based profiling (not a full
  workstream closeout; no ADR or fix yet).
---
# WS1 handoff: profiling and sampling - first baseline

**Status up front:** this covers the baseline-measurement stage only (primer -> papers -> baseline
run, per `RESEARCH_PLAN.md` section 2) - not an ADR, not a fix. Pagila (the dev database) has no
table anywhere near `ANALYZER_FULL_SCAN_MAX_ROWS` (1,000,000), so `TABLESAMPLE` never actually fires
there; per the owner-delegated scope decision recorded at the bottom of
`docs/research/primers/WS1-sampling.md` (2026-12-08), this baseline forces sampling on a planted
table instead, with a real exact full scan on the same table as ground truth.

## 1. What changed
- Added `tests/evals/test_sampling_eval.py`: spins up a real Postgres (testcontainers), plants a
  20,000-row table with two columns of exactly known true cardinality (`high_card_val`: 18,000
  distinct values; `dup_test_val`: exactly one planted duplicate pair among otherwise-unique rows),
  constructs two `Settings` objects directly (`analyzer_full_scan_max_rows=1,000` to force 10%
  Bernoulli sampling, and the real `1,000,000` default for an exact full scan on the same table -
  never touching the shipped default), and runs the real production code
  (`core.analyzer.profiling.build_stats_query`, `core.analyzer.rules.miners.build_unique_check_query`
  / `evaluate_unique`) through both.
- No code in `core/analyzer/` changed - this is a measurement, not an upgrade.
- Report written to `tests/evals/reports/ws1-sampling.json`.

## 2. Why (papers)
No new literature - the WS1 primer already names the three sources this baseline draws on directly:
- Haas et al. 1995 and Charikar et al. 2000 (`docs/research/papers/haas1995-distinct-values.md`,
  `docs/research/papers/charikar2000-distinct-values-bounds.md`): no sample-based estimator can beat
  a `sqrt(n/r)` worst-case error floor. This baseline's 89.3% relative error on the sampled distinct
  count is a real, measured instance of that floor, not an edge case.
- Flajolet et al. 2007 (HyperLogLog) was read as the "what would a fundamentally different strategy
  look like" reference point; not used here (not in the stack), only cited for contrast.
- Abedjan 2015 (profiling survey) framed what to measure (estimation error, false-positive rate of
  closed-set/uniqueness claims under sampling).

## 3. Results
All numbers below are from the one test run in `tests/evals/reports/ws1-sampling.json`
(`uv run pytest tests/evals/test_sampling_eval.py -v`, 2026-12-08, 7.31s, 1 passed):

**Distinct-count estimation** (`high_card_val`, 20,000 rows, true distinct = 18,000):
- Exact full scan: 18,000 (matches the planted truth exactly, as it must).
- Sampled (10% Bernoulli, raw/unscaled - the exact query production code runs today): **1,926**,
  a **89.3% relative error**. The current code reports the count of distinct values the sample
  happened to contain; it does not scale by the sample fraction, so on a high-cardinality column the
  "approximate" distinct count is close to the sample size itself, not an estimate of the true
  cardinality.
- `pg_stats.n_distinct` (populated by `ANALYZE`, free at read time): **18,000.0 exactly - 0% error**,
  clearly closer than the sampled estimate on this planted data.

**False-"unique" rate** (`dup_test_val`, one planted duplicate pair among 19,999 otherwise-unique
values):
- Full scan: catches the duplicate on every run (`violations=1`, deterministic since
  `COUNT(DISTINCT)` over the whole table always sees both rows); `evaluate_unique` correctly returns
  `None` (refuses to claim uniqueness).
- 10%-sample `unique` check, 30 independent trials (Postgres's `TABLESAMPLE BERNOULLI` draws a fresh
  random sample every execution since production code never adds a `REPEATABLE` clause): **missed
  the duplicate in all 30/30 trials (100% measured miss rate)**, each time producing a `MinedRule`
  claiming the column unique. The analytic expectation (`P(both duplicate rows land in the same 10%
  sample) = 0.1^2 = 1%`, so `P(miss) ~= 99%`) matches the measured 100% well within the trial count.
- **A real gap found while measuring this, not fixed here:** `evaluate_unique`
  (`core/analyzer/rules/miners.py`) builds its `RuleEvidence` without ever passing
  `approximate=plan.approximate` - `RuleEvidence.approximate` defaults to `False`
  (`core/analyzer/rules/models.py`), so every one of the 30 falsely-"unique" rules in this test
  carried `evidence.approximate == False`, indistinguishable from a rule verified by a full scan.
  `core/analyzer/nodes.py`'s `_mine_single_column_rules` also runs `candidates_unique` /
  `build_unique_check_query` / `evaluate_unique` unconditionally - it never checks
  `profile.approximate` before attempting a `unique` candidate - so this is reachable in production
  today on any table over `ANALYZER_FULL_SCAN_MAX_ROWS`, not just in this synthetic test.

**Real cost:** $0 (no LLM calls anywhere in this file). One local Postgres container, ~7 seconds of
test time, local compute/IO only.

## 4. "Explain it in 2 minutes"
We built a table where we knew the true answers in advance: one column with exactly 18,000 distinct
values, another with exactly one duplicate pair hidden among otherwise all-unique values. Then we
asked the profiling code to estimate the first and the rule-mining code to judge the second, but
forced both to use a 10%-sample instead of reading the whole table (the same switch the real system
makes automatically on any table over a million rows). The distinct-count estimate was off by 89%,
confirming a 1995/2000 math result that says no sample-based estimator can do much better here.
Postgres's own free `ANALYZE` statistic did much better on this data. Worse, the uniqueness check
missed the one planted duplicate in all 30 tries - meaning the system would confidently (and
wrongly) tell a user "this column is unique" - and when it does, nothing in the rule's own evidence
says "by the way, this was only checked on a sample." That's the headline finding: not that sampling
is used, but that its uncertainty isn't being communicated downstream.

## 5. Five likely reviewer questions, with model answers
1. **"Why plant data instead of using Pagila directly?"** Pagila has no table near the 1,000,000-row
   threshold, so `TABLESAMPLE` never fires there today - measuring it at all requires either forcing
   the threshold down (what this baseline does, per the owner-delegated scope decision) or finding a
   bigger database. Forcing the threshold is cheaper, controllable, and the true cardinality is known
   exactly, which a real database's distinct count never is without a separate full scan.
2. **"Is 89.3% error representative, or did you pick a worst case?"** It's the expected shape for a
   high-cardinality column (true distinct close to row count) under a 10% sample - Charikar et al.'s
   bound says error should be large exactly in this regime (`sqrt(n/r)` grows with cardinality
   relative to sample size); a low-cardinality column (like `allowed_values` candidates already
   target) would show much less error. This baseline deliberately chose the regime where the
   literature predicts the floor bites hardest.
3. **"Doesn't `evaluate_unique` already reject on `violations > 0`, so isn't this structurally
   safe?"** That protects against the *opposite* mistake (a sample that wrongly shows a violation
   that isn't real - which can't happen, since any violation found is real). It does not protect
   against the measured failure mode here: a sample that shows *no* violations when a real one
   exists elsewhere in the table. The primer's idea 2 names exactly this asymmetry; this baseline
   measures how often it actually happens (100% in 30 trials at 10% sampling).
4. **"Why is this not an ADR yet?"** No candidate fix has been chosen or compared against
   alternatives - the candidate upgrades named in the plan (reuse `pg_stats` where fresh; never
   derive `unique`/`allowed_values` from a sample alone, verify with a bounded exact query; attach
   error bars) each have different cost/complexity tradeoffs that need to be compared with real
   numbers, which this baseline provides the first half of but doesn't yet decide between.
5. **"Is the missing `approximate` flag a WS1 bug or a pre-existing one?"** Pre-existing, and not
   WS1's to fix without its own ADR + spec (per `CLAUDE.md`'s spec-first loop) - this baseline's job
   was to measure and report it honestly, which it does (the test asserts this gap exists rather
   than silently working around it).

## 6. Three quiz questions for the owner
1. Why does a 10% Bernoulli sample catch a planted duplicate on average only 1% of the time, even
   though the sample itself is large (2,000 rows out of 20,000)?
2. `pg_stats.n_distinct` came out exactly right here (0% error) - should that mean "stop sampling,
   always use `pg_stats`," or is there a reason the plan still treats this as "measure, don't assume
   either way"?
3. The `evaluate_unique`/`RuleEvidence.approximate` gap found here is a pre-existing bug, not
   something WS1 is authorized to fix on its own - what should happen next: a WS1 ADR now, or should
   it be filed as a tracked defect first and folded into whichever ADR this workstream eventually
   writes?

## 7. "I can't yet explain" checklist
- [ ] Why `pg_stats.n_distinct` landed exactly on the true value (18,000.0, not merely close) on
      this specific planted, cyclic data shape - whether that's typical of `ANALYZE`'s default
      statistics target on data this size/shape, or a coincidence of this particular construction,
      is not yet understood and would need a second planted shape to check.
- [ ] Whether `pg_stats`'s own sample is stale relative to a connection's real ingestion pattern
      (only refreshed on `ANALYZE`/autovacuum, per the primer's third misconception) in a way that
      would matter for a customer's live database, as opposed to this one-time planted table that
      was `ANALYZE`d immediately after loading.

## Status
Baseline measurement complete and real (not simulated) on one planted table: distinct-count
estimation error (89.3% sampled vs. 0% for `pg_stats` on this data) and false-"unique" rate under
sampling (100% miss rate across 30 trials vs. a full scan's deterministic catch) are both measured
and reported in `tests/evals/reports/ws1-sampling.json`. A real, pre-existing gap was found and
documented (not fixed): `evaluate_unique` never flags its `RuleEvidence.approximate`, and
`core/analyzer/nodes.py` never gates a `unique` candidate on `profile.approximate`, so a sampled
table can produce a confidently-wrong "unique" rule indistinguishable from an exact one. No ADR
yet - the candidate upgrades (`pg_stats` reuse, exact-verification-before-confirming, error bars)
still need to be compared with their own cost/complexity tradeoffs before a decision is made.
