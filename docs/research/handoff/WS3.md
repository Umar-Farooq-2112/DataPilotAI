---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS3 handoff note - first baseline measurement (not a full workstream closeout).
---
# WS3 handoff: table/column meanings - first baseline

**Status up front:** this covers the *baseline* stage only (primer -> papers -> baseline run, per
`RESEARCH_PLAN.md` section 2) - not the payload ablation, not the ColSQL/downstream-accuracy
comparison, and no ADR yet. Those are larger, separate steps with their own budget/scope decisions.

## 1. What changed
- Built `tools/kb_eval/meanings_eval.py`: runs `core.analyzer.meanings.infer_table_meanings` - the
  real production function, not a reimplementation - over a connection's tables, `--llm-provider
  fake` for a zero-cost pipeline check, `--llm-provider real` gated by `--confirm` and
  `EVAL_BUDGET_USD` (now set to $5, per your decision).
- Downloaded BIRD's official "mini_dev" subset (11 real databases, PostgreSQL-native, per your
  decision for a small BIRD subset) and loaded `superhero` (10 tables, 750 superheroes + lookup
  tables) into Postgres for the first real run.
- Added a real, verified `ModelPrice` row (`azure_openai`/`gpt-5-mini`: $0.25/1M input, $2.00/1M
  output - public pricing, cross-checked across independent sources) - there was no pricing data
  configured at all before this, so no real-spend estimate could have been printed honestly.
- Ran the baseline: all 10 tables of `superhero`, real model, `tests/evals/reports/ws3-meanings-
  bird-superhero-real.json`.

## 2. Why (papers)
8 verified sources already covered the ground this baseline draws on (ColSQL for the eval design;
Sherlock/Sato/Korini/ArcheType for semantic typing; Shankar et al. for why an LLM judge needs its
own validation) - see `docs/research/papers/` and the WS3 primer. This baseline doesn't add new
literature; it's the first point where the existing production code meets real data under that
literature's own framing.

## 3. Results
**Bugs found and fixed while building this (all regression-tested, all independent of the
baseline's own result):**
- `core/llm_gateway/providers/fake.py`'s deterministic schema-stub filler only handled flat
  object schemas - a nested `object`/`array` property (exactly `kb_meanings`'s own
  `RESPONSE_SCHEMA` shape) came back as the literal string `"fake"`, failing validation. Fixed
  with a recursive fill that also picks an enum's first value.
- The eval harness's own LLM-call wiring assumed a real engine run's `run_id`/`step_id` (both
  required, non-null, on `core.engine.llmcontext.EngineLlmContext`) - this script has neither,
  since it calls `infer_table_meanings` directly rather than through the engine. Fixed with a
  small eval-local context (`_EvalLlmContext`) using `CallContext`'s own nullable
  `run_id`/`step_id` fields, rather than loosening the production class's types.
- `core/llm_gateway/gateway.py`'s `StructuredOutputFailed` gave zero diagnostic information when
  raised - found while chasing a real (transient, not reproduced on retry) structured-output
  failure against the real model. Fixed by logging the validation errors and a truncated response
  snippet at the point of failure, so a future real failure is debuggable instead of opaque.

**The baseline result itself:** all 10 tables produced well-formed, schema-valid, genuinely
accurate descriptions - e.g. `superhero.full_name` was correctly described as ~16% missing/masked
and flagged `pii: true` even though the masked values themselves gave no direct signal (the model
reasoned from the column's semantics, not just its raw values); `alignment`/`attribute`/`colour`
were correctly identified as lookup tables with their actual label sets. This is **not yet a
quality score** - there's no gold reference being compared against (ColSQL's own gold descriptions
have no confirmed public download location as of this writing) - it's a correctness check that the
current system works well on real, external, previously-unseen data, the same category of result
as WS0's "proves the pipeline runs end to end," not a measured accuracy number.

**Real cost:** $0.046 total (21 LLM calls) across every attempt this session, including two failed
early harness-bug attempts and one transient model failure that succeeded on its own retry - all
well inside the $5 `EVAL_BUDGET_USD`, confirmed before spending per the pre-flight estimate.

## 4. "Explain it in 2 minutes"
We pointed the system that writes plain-English descriptions of database tables/columns at a
real, external dataset it had never seen (health/comic-book "superhero" data from an academic
benchmark), instead of the databases we'd already been testing against. It worked correctly and
produced genuinely useful descriptions - including correctly flagging a column as containing
personal data even though the actual values were masked, by reasoning about what the column
clearly represents. Along the way we found and fixed three real bugs in supporting
infrastructure (a test-double that mishandled complex data shapes, a wiring assumption that only
held inside the full production pipeline, and an error message with no diagnostic detail) - none
of which affected real customer usage before now, since nothing had exercised these exact paths
outside the full engine before.

## 5. Five likely reviewer questions, with model answers
1. **"Is this a measured accuracy result?"** No - there's no gold reference to compare against
   yet. It's a correctness/robustness check (does the real system work on real, unseen data)
   distinct from "how good is it," which needs ColSQL's gold set or an owner-labeled sample.
2. **"Why BIRD's `superhero` specifically, not a bigger database?"** Smallest of the 11 mini_dev
   databases (237KB) with the most tables (10) relative to size - fastest, cheapest first pass;
   nothing about the result depends on it being this specific database.
3. **"The first full run failed with a structured-output error - was that a real bug?"** Not
   reproduced on retry with the same table/prompt, and now logged in detail if it recurs - most
   likely either a transient model-side hiccup or a borderline case the repair-retry mechanism
   recovers from most of the time. Worth watching for a pattern, not yet concluded to be a
   deterministic bug.
4. **"Why does `full_name` get `pii: true` with no raw PII values visible?"** The model reasoned
   from the column's role (a person's name field) and the masking pattern itself, not from
   unmasked content - consistent with the intended design (PII judgment shouldn't require seeing
   real PII to make).
5. **"What's the actual next WS3 step?"** The payload ablation (names-only vs. +stats vs.
   +samples vs. +relationships vs. +neighbors) across more of the mini_dev databases, and/or the
   ColSQL/downstream-accuracy comparison once its gold descriptions are locatable - both larger,
   separately-budgeted steps, not started here.

## 6. Three quiz questions for the owner
1. Why does a baseline run with no gold reference still count as a real result, not "nothing
   measured yet"?
2. Why was `_EvalLlmContext` written as a new small class instead of just passing dummy
   `run_id="kb_eval"` strings to the existing `EngineLlmContext`?
3. What's the actual difference between "the pipeline fails closed on this candidate" (WS2's
   `QueryTooExpensive` fix) and "the pipeline fails open with no diagnostics" (the
   `StructuredOutputFailed` gap fixed here) - why is one a correctness fix and the other an
   observability fix?

## 7. "I can't yet explain" checklist
- [ ] Whether the one transient structured-output failure was specific to `gpt-5-mini`'s behavior
      under this particular prompt/schema combination, or could recur on any table - no second
      data point yet
- [ ] Whether BIRD mini_dev's own `database_description/*.csv` files (present but unused in this
      baseline) are close enough to ColSQL's gold descriptions to substitute for them, or whether
      that substitution would itself need validating before relying on it

## Status
Baseline run complete and real (not a score, a correctness check) on one BIRD mini_dev database.
Three real infrastructure bugs found and fixed, regression-tested. The payload ablation and
downstream/ColSQL comparison - the steps that would produce a measured quality number and lead to
an ADR - are not started; both are real-budget, real-scope decisions of their own.
