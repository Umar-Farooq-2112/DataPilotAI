---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: Plain-language primer on WS5 (trends) - a deliberately minimal workstream, per the plan's own decision.
---
# WS5 primer: trends

## Why this workstream is different from the others
`RESEARCH_PLAN.md`'s own WS5 entry already makes the decision: "keep it minimal and deterministic,
evaluate once on planted trends, and say clearly it is not a research contribution. Do not spend
LLM budget here." Unlike every other workstream, WS5 isn't an open question to measure - it's a
documented, deliberate scope boundary. This primer exists so that boundary is itself traceable
(what alternative was considered and why it wasn't taken), not so a baseline gets built.

## The two ideas you need
**1. `compute_trends` is already fully deterministic - counts, shares, period-over-period growth,
no model call (`core/analyzer/trends.py`).** There is no LLM output to validate here the way WS3's
descriptions or WS4's rule explanations need validating - trends are either computed correctly
(a unit-testable, pure function question) or not.

**2. More sophisticated time-series methods exist and were considered, not missed.** STL
(Cleveland et al. 1990) decomposes a series into trend/seasonal/remainder components, handling a
seasonal pattern that itself changes over time. PELT (Killick, Fearnhead, Eckley 2012) finds
statistically optimal changepoints at linear cost. Either could, in principle, detect a "real" shift
in a metric more precisely than today's period-over-period growth number - but adopting either is a
genuine scope increase (new dependency, more complex output to explain to an end user), which is
exactly what the plan's decision defers, not an oversight this primer is meant to fix.

## What WS5 actually delivers
Per the plan: a single "evaluate once on planted trends" check (inject a known trend/seasonal
pattern into test data, confirm `compute_trends` reports it correctly) - a correctness check on the
existing deterministic code, not a comparison of methods. No payload ablation, no LLM eval, no
dev/test split measurement in the WS0 sense.

## Common misconceptions
- "WS5 not having an eval like WS2/WS3/WS4 means it was skipped." It was scoped down deliberately,
  in writing, by the plan itself - the two paper notes above exist precisely so that scoping
  decision has a citable "what was considered instead" record, the same traceability every other
  workstream's ADR provides, just without needing a full ADR for a decision this narrow.
- "STL/PELT would obviously be better, so they should be adopted anyway." Both add real complexity
  (a new dependency per `CLAUDE.md`'s rule that any new dependency needs an ADR and owner approval)
  for a benefit (seasonality-aware trend detection) the plan explicitly judges isn't worth it for a
  P2, non-research-contribution feature today - a future real demand for it is a reason to reopen
  this, not evidence the current decision was wrong.

## Scope note
No implementation step is proposed here beyond what `RESEARCH_PLAN.md` already specifies (the
single planted-trend evaluation) - that single check is small enough to not need separate owner
scoping the way LLM-spend or fault-injection decisions do elsewhere: it costs no LLM budget, touches
no customer data (a planted, synthetic table in a throwaway container), and its own pass/fail
criterion is exact arithmetic, not a judgment call. Run; see `docs/research/handoff/WS5.md` for the
result - this closes WS5 per the plan's own minimal-scope decision.
