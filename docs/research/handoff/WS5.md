---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS5 handoff - the single planted-trend check the plan's own minimal scope calls for.
---
# WS5 handoff: trends - planted-trend check

**Status up front:** per `RESEARCH_PLAN.md`'s own WS5 entry, this workstream is "not a research
contribution" by design - keep `compute_trends` minimal and deterministic, evaluate once on planted
trends, do not spend LLM budget. This note closes that single check. There is no ADR, no payload
ablation, no further measurement planned for WS5.

## 1. What changed
- Added `tests/evals/test_trends_eval.py`: spins up a real Postgres (testcontainers), plants a known
  month-over-month pattern (10 events two months ago, 15 events last month - a planted +50% growth),
  runs `core.analyzer.trends.compute_trends` - the real production function - against it through a
  `PostgresConnector`, and asserts the measured output matches the planted numbers exactly: monthly
  counts, growth percentage, categorical top-value shares, and the monthly money sum.
- No code in `core/analyzer/trends.py` changed - this is a correctness check on existing code, not an
  upgrade.
- Report written to `tests/evals/reports/ws5-trends.json`.

## 2. Why (papers)
No new literature. The WS5 primer already recorded STL (Cleveland 1990) and PELT (Killick 2012) as
considered-and-declined alternatives (seasonality-aware trend detection), and the plan's own decision
is to not build either for a P2, non-research-contribution feature. This check verifies the simpler,
already-shipped period-over-period approach computes correctly, nothing more.

## 3. Results
All planted numbers were reported back exactly (no estimation involved - `compute_trends` runs full,
unsampled aggregate queries at this table size):
- Monthly counts: 10.0 then 15.0, in order.
- `growth_month_over_month_pct`: 50.0 (exact match to `(15-10)/10*100`).
- `growth_week_over_week_pct`: `None`, correctly, since no planted rows fall in the last 4 weeks (the
  series has fewer than 2 points, the documented `None` condition).
- Categorical top-value shares (`status`): `b` 0.6, `a` 0.4, matching the planted 15/25 and 10/25.
- Monthly money sum across both periods: 4000.0, matching `10*100 + 15*200`.

**Real cost:** $0 (no LLM calls - `compute_trends` has none). One local Postgres container, ~4
seconds of test time.

## 4. "Explain it in 2 minutes"
We planted a database table where we already knew the answer - sales went up by exactly 50% from one
month to the next - and asked the trends code to tell us what happened. It reported exactly 50%, and
every other number it computed (monthly totals, category shares) also matched what we'd planted. This
is the single check the plan calls for here: trends are deterministic arithmetic over real query
results, so correctness is a yes/no question, not something that needs a measured accuracy score the
way WS3's LLM-written descriptions do.

## 5. Five likely reviewer questions, with model answers
1. **"Why no ADR or payload ablation for this workstream?"** The plan's own WS5 entry already made
   that decision in writing before any code was touched - trends are deterministic, so there's no
   alternative-technique comparison to run the way WS1-WS4 need one.
2. **"Doesn't a passing test already prove this without a special eval?"** The existing unit tests
   (`tests/unit/analyzer/test_trends.py`) check the pure parsing/growth-percentage functions against
   synthetic `ResultSet` objects; this eval is the one place the real SQL (`date_trunc`, the monthly
   window, the money aggregation) runs against an actual Postgres with a known answer - it closes a
   different gap than the unit tests do.
3. **"What would make you revisit the 'keep it minimal' decision?"** A real customer asking for
   seasonality-aware trend detection, or evidence that period-over-period growth is misleading on
   real customer data with strong within-month seasonality - neither has been observed.
4. **"Why plant exactly a 50% change and not something else?"** Arbitrary but exact and easy to
   verify by hand; the check is about whether the pipeline reports the true number correctly, not
   about which true number was chosen.
5. **"Is $0 spend here consistent with the rest of the research track?"** Yes - `compute_trends` was
   already identified as the one workstream the plan explicitly says should spend no LLM budget, and
   this eval does not call `core/llm_gateway` at all.

## 6. Three quiz questions for the owner
1. Why does WS5 not need a dev/test database split the way WS0-WS4 do?
2. What's the actual difference between what `tests/unit/analyzer/test_trends.py` already checked
   and what this new eval adds?
3. If a future customer complaint turned out to be about seasonality (e.g. "it says growth cratered"
   during a predictable low month), would that be a bug in `compute_trends`, or evidence to reopen
   the STL/PELT alternative this workstream declined?

## 7. "I can't yet explain" checklist
- [ ] Whether real customer timestamp data (timezones, DST, partial months at connection time) could
      break the exact-match assumption this planted check relies on - not tested here, since the
      plant used UTC `timestamptz` values deliberately placed mid-month.

## Status
Closed. The single planted-trend check `RESEARCH_PLAN.md` specifies for WS5 is done, passing, with a
real (not simulated) result against a real Postgres container. No further WS5 work is planned per the
plan's own minimal-scope decision.
