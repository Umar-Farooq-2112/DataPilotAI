---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Decision record for WS0's eval-runner and confidence-interval design, backing SPEC-020.
---
# ADR-013: WS0 eval runner - one generic, budget-aware harness with bootstrap CIs

**Status:** accepted (approved by owner, 2026-12-08)
**Date:** 2026-12-07
**Decided in:** SPEC-020

## Context
Every research workstream (WS1-WS9) needs to turn "did this get better" into a number with
honest uncertainty, and needs to do it the same way, or results across workstreams won't be
comparable. Today only one eval exists (`tests/evals/test_rule_mining.py`), it is specific to
rule mining, it calls analyzer functions directly rather than running the real engine, and it
reports point-estimate precision/recall with no confidence interval. The core path
(`build_analysis_workflow()` through `core/engine` against a live Postgres) has also never
been run end to end (`docs/research/AUDIT.md` blocker 1) - so before any measurement is
trustworthy, the pipeline itself needs proving.

## Decision
1. Build one generic, reusable eval runner (`tools/kb_eval/`) rather than a per-workstream
   script, modeled on Papenbrock et al. 2015's own justification for re-implementing every
   competitor under one shared harness instead of trusting each paper's own numbers
   (`docs/research/papers/papenbrock2015-fd-discovery.md`): a shared harness is what makes
   variants comparable at all.
2. Report precision/recall/F1 with 95% bootstrap confidence intervals
   (`docs/research/papers/efron1979-bootstrap.md`), resampling the comparison unit (table,
   column, relationship, or rule - never individual rows), consistent with the plan's "split by
   database, not rows" principle. No parametric-normal CI is used, since true/false-positive
   counts on a handful of tables are not well-approximated by a normal distribution.
3. Knowledge-item kinds are scored separately (table/column meaning, relationship, rule,
   trend) rather than one pooled number, following the profiling-task taxonomy in
   `docs/research/papers/abedjan2015-profiling-survey.md` (single-column vs. multi-table
   claims are different kinds of claim and fail differently - pooling them would hide which
   category regressed).
4. The first live run against each database uses the `fake` LLM provider (already in
   `core/llm_gateway/providers/fake.py`) so pipeline correctness is proven at zero cost before
   any real-tier spend; a real-tier run requires an explicit `--confirm` and is still capped by
   a new `EVAL_BUDGET_USD` setting, checked before the gateway call (not after).
5. `EVAL_BUDGET_USD` is new and separate from the existing `llm_run_budget_usd` - the existing
   setting caps one engine run's spend; this one caps one eval invocation, which may drive
   several runs across several databases.

## Consequences
- Easier: every later workstream (WS1-WS9) reuses the same runner, metrics module, and
  database registry instead of writing its own comparison script; results across workstreams
  are reported in a consistent shape and are directly comparable.
- Harder: the runner must run through the real engine (not call analyzer functions directly
  like `test_rule_mining.py` does today), so it needs the engine's worker/queue machinery
  running, not just a database connection - this is intentional (the goal is proving the real
  path works) but is more setup than a direct function call.
- Must watch: `tests/evals/test_rule_mining.py` is not replaced by this ADR - it keeps gating
  rule-mining recall/decoys in CI (R13 of SPEC-008) and should migrate to use
  `tools/kb_eval/metrics.py`'s functions in a later, separate change so there is only one
  precision/recall/F1 implementation in the repo, not two.
- Must watch: bootstrap CIs on very small samples (a database with 3-4 tables) will be wide
  enough to be uninformative; the handoff note must say so plainly rather than imply false
  precision.

## Alternatives considered
- **Keep per-workstream scripts, no shared harness.** Rejected: this is exactly what
  Papenbrock et al. show produces incomparable, cherry-picked-looking results across
  algorithms/workstreams; a shared harness is cheap to build once and the plan's WS9
  ("does the better map give better tools") needs every earlier workstream's numbers in one
  comparable shape.
- **Parametric (normal-approximation) confidence intervals instead of bootstrap.** Rejected:
  cheaper to compute but invalid for small counts of true/false positives, which is the typical
  case per database/kind here (a handful of tables or mined rules); the bootstrap makes no
  such assumption and Efron 1979 shows it performs at least as well even when the normal
  approximation would also be valid.
- **Call analyzer functions directly instead of running the real engine**, matching the
  existing `test_rule_mining.py` pattern. Rejected for the *first* live run specifically:
  the audit's blocker 1 is that the engine path itself was never exercised, so a function-level
  eval would not retire that risk. Once the engine path is proven (`baseline-v0`), later,
  faster-iterating workstream evals may call functions directly again - that is a
  per-workstream choice, not re-litigated here.
- **One pooled precision/recall/F1 across all knowledge-item kinds.** Rejected: hides which
  category (e.g. relationships vs. rules) regressed when a later workstream's variant is
  compared, per the profiling taxonomy's own separation of single-column vs. multi-table
  claims.
