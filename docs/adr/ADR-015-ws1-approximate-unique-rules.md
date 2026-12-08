---
status: proposed
owner: research
last_reviewed: 2026-12-08
purpose: Decision record for WS1's measured gap - a `unique` rule mined from a sampled table was indistinguishable from one proven by a full scan.
---
# ADR-015: `unique` rules mined from a sampled table must be marked soft and lower-confidence, not hard

**Status:** proposed (owner-delegated fix, approved in chat 2026-12-08)
**Date:** 2026-12-08

## Context
`docs/research/handoff/WS1.md`'s baseline measured, on a planted 20,000-row table with a known
duplicate pair: a full scan caught the duplicate on every run, but a 10%-Bernoulli-sampled `unique`
check missed it in 30/30 independent trials (a 100% false-"unique" rate, consistent with the
analytic catch probability `p^2 = 1%` for a 10% sample). Despite this, `core/analyzer/rules/
miners.py`'s `evaluate_unique` never set `RuleEvidence.approximate` (the field already exists on
`RuleEvidence`, default `False`, just never passed), and `core/analyzer/nodes.py` called it
unconditionally with no gate on `profile.approximate`/`plan.approximate`. The result: a `unique`
rule mined from a sampled table was reported identically (`soft=False`, full confidence, no
`approximate` flag) to one proven by an exact full scan - even though, per the WS1 primer's own
"idea 2," a sample can only ever *disprove* uniqueness (finding a duplicate is conclusive), never
*confirm* it (finding none is weak evidence, not proof).

## Decision
Thread the sampling plan's `approximate` flag through to `evaluate_unique`. When `approximate=True`
and no violation was found (today's only path to a `unique` rule - `violations > 0` already returns
`None` unconditionally, so a *confirmed-not-unique* sample never becomes a misleading rule either
way):
- Still propose the rule - never silently drop it. A human may still want to see and confirm it;
  dropping it entirely would hide real signal the full-scan case already surfaces correctly.
- Set `evidence.approximate = True` so any downstream consumer (the UI, a future write-guard) can
  tell the difference between full-scan-proven and sample-suggested evidence.
- Mark it `soft = True`, matching the project's existing convention for a rule that holds "often,
  not provably always" (`column_comparison`'s existing soft rules).
- Halve its `confidence` (`UNIQUE_APPROXIMATE_CONFIDENCE_PENALTY = 0.5`) relative to what the same
  evidence would score on a full scan, so it sorts and displays as meaningfully less certain.

This is a "fail closed" choice per `CLAUDE.md`'s hard rule: when the check that would normally
justify a hard guarantee (an exhaustive scan) cannot run, the system must not present the same
confidence level as if it had.

## Alternatives considered
- **Keep current behavior (do nothing).** Rejected: this is the measured bug being fixed. A `unique`
  rule silently indistinguishable from a full-scan-proven one is reachable in production today on
  any table over `ANALYZER_FULL_SCAN_MAX_ROWS`, and could plausibly be used downstream (e.g. a
  future write guard) as if it were a real guarantee.
- **Skip `unique` candidates entirely when the table is approximate (propose nothing).** Rejected:
  throws away real, useful signal. A sample that finds no duplicate across e.g. 100,000 sampled
  rows is still meaningful evidence a reviewer may want to see and confirm - it just isn't proof.
  The chosen option (propose, but flagged and discounted) keeps the information without
  overclaiming it.
- **Run a bounded exact `COUNT(DISTINCT)`/duplicate check anyway, ignoring the sampling threshold,
  specifically for `unique` candidates.** Rejected for this fix: would reintroduce the exact cost
  problem `ANALYZER_FULL_SCAN_MAX_ROWS` exists to avoid, on exactly the large tables where it
  matters most. Worth considering as a future, narrower idea (e.g. a cheap existence-only
  duplicate-scan that doesn't require a full `COUNT(DISTINCT)`), not adopted here without its own
  measurement.

## Consequences
- Easier: downstream code (UI, future write-guard logic) can now tell a sample-suggested `unique`
  rule apart from a full-scan-proven one via `evidence.approximate` and `soft`, without needing to
  separately know the table's row count or re-derive the sampling threshold.
- Harder: none identified - this only affects rules that were already being reported with
  overclaimed confidence; no previously-correct full-scan behavior changes (`evaluate_unique`'s
  default `approximate=False` keeps existing callers' output byte-for-byte identical unless they
  explicitly opt in).
- Must watch: `UNIQUE_APPROXIMATE_CONFIDENCE_PENALTY = 0.5` is a reasonable, declared first guess,
  not a measured-optimal value - if a future eval finds the resulting confidence scores don't sort
  sensibly against other soft rules, revisit the constant, not the overall approach.
- Reversal criterion: if a future measurement shows sampled `unique` candidates are so rarely
  confirmed by reviewers that they're not worth surfacing at all, switch to the
  "skip entirely" alternative above instead of discounting them.
