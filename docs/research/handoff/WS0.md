---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS0 handoff note - foundation (live run, baseline tag, generic eval runner).
---
# WS0 handoff: foundation

## 1. What changed
- `tools/kb_eval/`: `metrics.py` (precision/recall/F1 + bootstrap CI, pure), `databases.py` (dev/
  test registry), `budget_guard.py` (stop-before-call on budget), `provider_guard.py` (fail-closed
  check that `--llm-provider fake` really is fake, added after an incident - see section 3),
  `run.py` (the CLI: estimate -> guard -> `start_analysis` -> poll -> score -> report).
- `core/common/settings.py`: `eval_budget_usd` (env `EVAL_BUDGET_USD`), separate from the
  existing `llm_run_budget_usd`.
- `Makefile`: `make eval` target.
- `tests/evals/fixtures/pagila_ground_truth.json`: 36 real declared FKs, introspected directly
  from `information_schema` on the live Pagila database (not invented, not estimated).
- Docs: `docs/testing/test-databases.md` (dev/test split), `docs/runbooks/testing.md` (`make
  eval` row + the provider-guard note).

## 2. Why (papers used) and what alternatives were rejected
- Abedjan 2015 (profiling-task taxonomy): knowledge-item kinds are scored separately, not pooled,
  because they are different categories of claim.
- Efron 1979 (bootstrap): percentile bootstrap over the comparison unit (table/column/
  relationship/rule), not a parametric normal CI - invalid for small true/false-positive counts.
- Papenbrock 2015 (FD-discovery evaluation methodology): the direct justification for building
  one *generic* harness every workstream reuses, rather than a bespoke script per workstream.
- Rejected: per-workstream ad hoc scripts (incomparable results, the exact failure mode Papenbrock
  2015 documents); calling analyzer functions directly instead of the real engine for the *first*
  live run specifically (would not have retired the audit's blocker 1 - the engine path itself was
  never proven).

## 3. Results
**Live engine run, Pagila** (`run_01M993WW6QK8MHF77AR0R6142P`, real Azure `gpt-5-mini`, real
engine, `tests/evals/reports/pagila-baseline-v0.json`): succeeded end to end -
26 table meanings, 141 column meanings, 43 relationships, 220 rules, 17 trends persisted.
Relationship precision 0.84, recall 1.0, F1 0.91 (via `kb_persist`'s stored items, which include
the trivial declared-FK passthrough at confidence 1.0 - this is *not* the same measurement as
WS2's "declared FKs hidden" eval, which is the one that actually tests the inference mechanism).

**Live engine run, Datapilot Store (small)**: triggered (`run_01M9950XSENFQDDE6JT60D7Z11`);
result pending at the time of writing - see the "not yet closed out" note below.

**Incident, same day:** the first attempt at this live run made ~30 real calls to Azure
`gpt-5-mini` (28 ok, 2 `InvalidRequest`, ~32k input + ~37k output tokens) despite
`--llm-provider fake`, because that flag only gated the CLI's own pre-flight message - it never
controlled which provider the engine actually calls (`model_routes`, independent of the CLI).
Caught by inspecting worker logs and the cost ledger (which showed `$0.00` only because no
`ModelPrice` row exists for this model - not because the calls were free). Fixed with
`tools/kb_eval/provider_guard.py`: before any `--llm-provider fake` run starts, it now reads the
real `model_routes` config and refuses to start unless every analyzer tier actually resolves to
the `fake` provider. Two regression tests reproduce the exact incident and would have caught it.

**Honest limitation:** `EVAL_BUDGET_USD` only gates a declared **real-provider** run (one that
already requires `--confirm`); the incident happened on what was supposed to be a cost-safe path,
not a budget-exceeded one, which is exactly why the provider guard (not the budget guard) was the
right fix.

## 4. "Explain it in 2 minutes"
We never actually knew if the knowledge-map pipeline worked end to end against a real database -
only its pieces were unit-tested. So first we proved it runs (it does, against Pagila, for real,
through the real queue-based engine). Then we built one shared way to measure "did this get
better" - precision/recall/F1 with bootstrap confidence intervals, because with only a handful of
tables per database, a plain average would be misleadingly precise. Along the way we found that
our own safety flag for "don't spend real money" didn't actually work, fixed it, and wrote a test
that would catch it next time. Every later workstream (relationships, meanings, rules) now reuses
this same harness instead of writing its own one-off comparison script.

## 5. Five likely reviewer questions, with model answers
1. **"Why bootstrap instead of a normal-approximation CI?"** Because precision/recall on a
   handful of tables/relationships per database are not well-approximated by a normal
   distribution - the bootstrap makes no such assumption, and Efron 1979 shows it performs at
   least as well even when the normal approximation would also be valid.
2. **"How do you know the incident's $0.00 cost reading was wrong, not actually zero?"** The
   worker logs show real `HTTP Request ... 200 OK` calls to `epochslab-ai-19674.cognitiveservices.
   azure.com` with real token counts (e.g. `tokens_in=763 tokens_out=1084`); the gateway's own log
   line reads `missing_price provider_kind=azure_openai model=gpt-5-mini` right before each
   `usd=0.0` - the gateway is explicit that it couldn't price the call, not that it was free.
3. **"Why didn't you just make the eval runner call the fake provider directly instead of relying
   on `model_routes`?"** Because the engine's nodes only ever call `ctx.llm`, which resolves
   routes from `model_routes` - that's the architecture's own boundary (nodes never choose a
   provider themselves). The fix had to be "verify the real routing, refuse if wrong," not "bypass
   the routing," which would have meant the eval no longer tests the real path.
4. **"Why generic across workstreams instead of a dedicated rule-mining-specific script, given
   `tests/evals/test_rule_mining.py` already exists?"** That existing harness stays - it's CI-gated
   and calls analyzer functions directly for speed. `tools/kb_eval` is for the *first* full-engine
   proof and for workstreams that need the real engine path, not a replacement.
5. **"What would make you reverse the 'keep current harness design' decision?"** If a later
   workstream's eval needs change-detection across many historical runs (not just one baseline vs
   one variant), a flat JSON-report-per-run design would need a database-backed results store
   instead - not needed yet, but noted as the condition that would trigger it.

## 6. Three quiz questions for the owner
(Answers hidden until the owner replies - see the open items below if you want to check your own
answers against what's written here.)
1. Why does the bootstrap resample *relationships* (or tables, or rules) rather than *rows*?
2. In the incident, why didn't `EVAL_BUDGET_USD` catch the problem?
3. What's the difference between the Pagila relationship score reported in this note (precision
   0.84) and WS2's Pagila relationship score (precision 0.82, then 0.83 after fixes)?

## 7. "I can't yet explain" checklist
- [ ] Why percentile bootstrap specifically, vs. BCa (bias-corrected and accelerated) bootstrap
- [ ] What `GatewayQueryExecutor` is for and why `tools/kb_eval` uses it instead of a raw
      connector
- [ ] Why the engine's step-claiming is safe under concurrent workers (not this workstream's
      question, but worth understanding before WS8)

## Status
`baseline-v0` tag: **not yet created** - pending the Datapilot Store run's completion (started,
see section 3) and your review of the provisional decisions in this note and ADR-013, since I
was unavailable to ask the 3 confirmation questions interactively when this was written.
