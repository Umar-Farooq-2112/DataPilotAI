---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS1 handoff - baseline measurement of TABLESAMPLE-based profiling, plus the same-day
  approximate-unique-rule fix (ADR-015).
---
# WS1 handoff: profiling and sampling - baseline, plus the approximate-unique-rule fix

**Update (same day, owner-approved "whatever required"):** the gap found in section 3 below
(`evaluate_unique` never flagging `RuleEvidence.approximate`) has been fixed, per
`docs/adr/ADR-015-ws1-approximate-unique-rules.md` - see section 8. The baseline measurement below
is unchanged and still the pre-fix record of what was found.

**Status up front:** this covers the baseline-measurement stage (primer -> papers -> baseline
run, per `RESEARCH_PLAN.md` section 2), now followed by a same-day fix (section 8) with its own ADR.
Pagila (the dev database) has no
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

## 8. Fix (same day, ADR-015)

The gap in section 3 is now fixed. `evaluate_unique` (`core/analyzer/rules/miners.py`) takes a new
`approximate: bool = False` keyword; `core/analyzer/nodes.py`'s `_mine_single_column_rules` now
passes `approximate=plan.approximate` at its one call site. When `approximate=True` and no
violation is found (the only path to a `unique` rule), the result is still proposed (never silently
dropped - a human may still want to confirm it) but:
- `evidence.approximate = True` (previously always `False`, the bug).
- `soft = True` (previously always `False` for `unique`).
- `confidence` is halved (`UNIQUE_APPROXIMATE_CONFIDENCE_PENALTY = 0.5`), a declared first guess,
  not a measured-optimal value (flagged as such in the ADR).

Alternatives considered and rejected: doing nothing (this is the bug), and skipping `unique`
candidates entirely on approximate tables (would throw away real signal a reviewer might want to
see). Full reasoning in `docs/adr/ADR-015-ws1-approximate-unique-rules.md`.

**Re-verified real-run confirmation:** `tests/evals/test_sampling_eval.py` was updated to assert the
fixed behavior instead of merely documenting the gap - re-run for real
(`uv run pytest tests/evals/test_sampling_eval.py -v`, 2026-12-08): still 1 passed, still 100%
sampled-miss-rate on the planted duplicate (sampling still can't catch what it doesn't see - the fix
doesn't and can't change *that*), but now `missed_rule_was_flagged_approximate is True` and
`missed_rule_was_soft is True` on every one of the 30 trials, where before both were `False`. 1
existing unit test gained a trivial `import pytest` fix needed for its own new assertions; no other
test or caller's behavior changed (`evaluate_unique`'s new parameter defaults to `False`, preserving
every existing full-scan caller's exact prior output).

Updated: the "Decision" column of the "Profiling" row in `docs/research/RESEARCH_PLAN.md`'s
traceability matrix (section 7) now names this fix instead of "TBD."

## 9. Fix (same day, ADR-016): the distinct-count estimator itself

The distinct-count-estimation question left open at the end of section 8 is now decided and
implemented, per `docs/adr/ADR-016-ws1-distinct-count-estimator.md`. Two more planted shapes
were measured on the same table (low-cardinality `low_card_val`, 5 true distinct values; skewed
`skewed_val`, one dominant value + 2,000 singleton-tail values, 2,001 true distinct) alongside the
original `high_card_val`, real run, `tests/evals/reports/ws1-sampling.json`:
`pg_stats.n_distinct` matched the true value exactly (0% error) on all three shapes, while raw
sampled `COUNT(DISTINCT)` ranged from exact (low-cardinality, where a 10% sample almost certainly
contains every value) to ~89-91% relative error (high-cardinality and skewed). **Decision:** use
`pg_stats.n_distinct` as the primary distinct-count estimator on an approximate table when
`pg_stats` has a row and its `ANALYZE` is fresh (`pg_stat_user_tables.last_analyze`/
`last_autoanalyze` within 7 days), falling back to the current raw sampled count only when
`pg_stats` has no row or is stale - never a naive inverse-sample-fraction scaling (measured to be
actively worse than doing nothing on the low-cardinality shape). Implemented in
`core/analyzer/profiling.py`, verified end to end (not just unit-tested) through the real
`BoundedQueryBuilder`/`QueryExecutor`/`validate_sql`/`PostgresConnector` pipeline - which required
a real, narrow addition to `core/db_gateway/validator.py`'s system-schema block (previously
`pg_catalog.pg_stats`/`pg_stat_user_tables` were unconditionally rejected; now allowed only alone,
only with an explicit safe-column list that excludes any column carrying raw customer values).
`ColumnProfile` gained `distinct_count_source` so a consumer can see which estimator actually ran.
Honestly flagged as still thin evidence for the regime that matters most: all three planted shapes
fit inside `ANALYZE`'s own default full-table sample size, so `pg_stats` effectively did a full
scan every time here - a genuinely large test-database table (where `ANALYZE`'s own sample is a
small fraction of the table) still needs to be checked before calling this policy fully settled.

## Status
Baseline measurement complete and real (not simulated) on one planted table: distinct-count
estimation error (89.3% sampled vs. 0% for `pg_stats` on this data) and false-"unique" rate under
sampling (100% miss rate across 30 trials vs. a full scan's deterministic catch) are both measured
and reported in `tests/evals/reports/ws1-sampling.json`. The gap found while measuring this -
`evaluate_unique` never flagging `RuleEvidence.approximate`, `core/analyzer/nodes.py` never gating a
`unique` candidate on `profile.approximate` - is now **fixed** (section 8, ADR-015), re-verified by
re-running the same real eval against the fixed code. The distinct-count-estimation question is
now also **fixed** (section 9, ADR-016): `pg_stats.n_distinct` is the primary estimator on a fresh,
approximate table, raw sampled `COUNT(DISTINCT)` the fallback, `distinct_count_source` on
`ColumnProfile` recording which one actually ran - measured real (not simulated) on three planted
cardinality shapes and re-verified through the real production query path, with the large-table
regime honestly flagged as still open for the next test-database run.
