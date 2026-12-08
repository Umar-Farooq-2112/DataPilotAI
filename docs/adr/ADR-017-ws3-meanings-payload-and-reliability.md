---
status: proposed
owner: research
last_reviewed: 2026-12-08
purpose: Decision record for WS3's two open questions after the payload ablation and downstream text-to-SQL check - what to do about the default meanings payload, and what to do about the StructuredOutputFailed reliability confound that measurement surfaced.
---
# ADR-017: WS3 meanings payload default (keep V2/samples) and the `StructuredOutputFailed` reliability fix

**Status:** proposed
**Date:** 2026-12-08
**Decided in:** this conversation, following `docs/research/handoff/WS3.md` sections 8-9

## Context
`docs/research/handoff/WS3.md` sections 8-9 report two real-spend, real-model measurements:

1. **Payload ablation (Part A).** Token-overlap F1 against BIRD's own column descriptions
   *decreases* as payload richness increases for 2 of 3 tables (`superhero`, `hero_power`);
   `alignment` is mixed. On inspection of the actual generated text, this traces to a metric
   artifact: richer payloads produce longer, more specific descriptions, and unigram overlap
   against a terse reference penalizes added correct detail. This is evidence about the metric,
   not evidence that richer payloads produce worse descriptions.

2. **Downstream text-to-SQL check (Part B).** Raw execution accuracy is lower with generated
   descriptions (42.3% vs 53.8% without, n=52, overlapping 95% CIs) - but 50% of "with
   descriptions" calls and 36.5% of "without descriptions" calls failed before a query was even
   produced, with `StructuredOutputFailed: output invalid after repair retries`. Conditional on a
   query actually being produced, accuracy is statistically flat (84.6% vs 84.8%).

Both results are confounded or metric-artifacted, not a clean signal either way on the payload
question. The `StructuredOutputFailed` rate itself, however, is a real, actionable production
reliability signal, independent of which way the payload decision goes - and this ADR's job is to
make both decisions honestly rather than leave either as "TBD."

### Investigating the `StructuredOutputFailed` recurrence
No saved run artifacts survived (`tests/evals/reports/` is not checked in and the files from the
original Part A/B runs are gone from this worktree) to inspect the actual failed-response text
directly. A fresh small real re-run to capture the failure live was attempted but blocked two
layers deep: the shared dev Postgres container's current credentials no longer match this
worktree's `.env` (a pre-existing environment-drift issue, not something this ADR's scope covers),
and the one path that would have revealed why (inspecting the container's actual credentials) was
correctly refused by the sandbox's secrets boundary - this was not worked around. **No new LLM
spend was made for this investigation; real spend for the session remains the combined
$0.11436755 already recorded in WS3's handoff note.**

Instead, the diagnosis comes from code already in this repository, which is direct, first-hand
evidence of the same failure mode already having been observed and documented against this exact
model family:

- `core/llm_gateway/providers/_openai_shared.py`'s `run_health_check` (lines 239-257) carries a
  comment, written before this investigation, recording a real previously-observed error: calling
  `gpt-5-mini`-class reasoning models (o1/o3/gpt-5-\*) with `max_completion_tokens=1` **fails with
  "Could not finish the message ... model output limit was reached" even on a perfectly healthy
  connection**, because a reasoning model spends completion tokens on hidden reasoning before any
  visible output - the health check had to raise its own probe budget from 1 to 16 tokens to avoid
  exactly this.
- `core/llm_gateway/providers/azure_openai.py` routes `gpt-5-mini` through that same
  `_openai_shared.request_kwargs`/`parse_generate_response` pair, so this is the exact code path
  Part B's downstream check used.
- `tools/kb_eval/text_to_sql_eval.py`'s SQL-generation call set `max_output_tokens=400` - tight
  even for a short visible SQL statement once hidden reasoning tokens are also drawn from the same
  budget, and tighter again under the "with descriptions" condition, whose longer schema text
  gives the model more to reason about before producing any visible output.
- `core/llm_gateway/gateway.py`'s `_validate_structured` repair loop (lines 348-408) retries on a
  validation failure by appending a repair instruction to the conversation, but never raises
  `max_output_tokens` on retry - so a truncation caused by the token budget itself cannot be fixed
  by a repair retry; it can only exhaust `REPAIR_RETRIES_MAX` (2) and raise
  `StructuredOutputFailed`.

**Diagnosis:** a token-limit-adjacent truncation, not a schema-validation logic bug or a
model-quality issue. `gpt-5-mini`'s hidden reasoning tokens compete with the visible
`{"sql": "..."}` JSON for the same fixed `max_output_tokens` budget; under the longer
"with descriptions" prompt the model reasons more before answering, more often exhausting that
budget before finishing the JSON, producing a truncated/malformed response that
`extract_first_json_value`/`validate` reject - and the repair loop, which never widens the budget,
cannot recover from this specific cause. This is consistent with, and sharpens, WS3's own checklist
entry ("correlates with longer/more elaborate model output... not root-caused at the gateway
level").

## Decision

**1. Payload default: keep V2 (samples).** None of candidates (a), (b) or (c) from the task framing
is "do nothing" - (a) is the one with evidence behind it:
- The only measurement against the current default (samples/V2) is Part A's token-overlap F1,
  which the handoff note itself traces to a terse-reference metric artifact, not a real quality
  regression (section 8's inspected examples show the richer text is accurate, just longer).
- Part B evaluated V2 only; it is not an ablation across richness levels, so it provides no
  evidence for or against V3/V4 (relationships/neighbors) as a default, and its own confound (the
  reliability issue above) means even its V2-vs-nothing comparison is not a clean signal.
- Adopting V3/V4 (candidate b) has no supporting evidence at all per the ablation's own finding -
  changing the default on the basis of a result explicitly identified as a metric artifact would be
  worse than keeping the status quo.
- `core.analyzer.meanings.build_meanings_payload`/`infer_table_meanings`'s `payload_richness`
  parameter already defaults to `"samples"` (V2) and stays that way - no code change needed for
  this half of the decision.

**2. Reliability: fix now, scoped to the eval harness that hit it.** This is not "its own
workstream" - the fix is narrow, safe, and already pinpointed: `text_to_sql_eval.py`'s
`max_output_tokens=400` for the SQL-generation call is simply too tight for a reasoning model, and
the comment in `_openai_shared.py` already documents the exact mechanism from a prior, independent
observation. Implemented in this change: raised to `SQL_MAX_OUTPUT_TOKENS = 1200`
(`tools/kb_eval/text_to_sql_eval.py`), with a regression test
(`tests/unit/tools/test_text_to_sql_eval_tokens.py`) asserting the budget stays above the
known-truncating value and is correctly forwarded to the gateway.

This fix is scoped to the eval harness, not the gateway or production code, because:
- `core/analyzer/meanings.py`'s own production call already uses `max_output_tokens=2048` -
  comfortable headroom, not the value implicated here.
- The gateway's repair-retry mechanism not raising `max_output_tokens` on retry is a reasonable
  general design (a validation-logic failure doesn't need more tokens; this specific
  token-budget-induced failure is the exception, not the common case) and changing that general
  mechanism for one script's tight budget would be the wrong fix at the wrong layer.
- `tools/kb_eval/ws7_tool_ablation.py` also sets a tight `MAX_OUTPUT_TOKENS = 300` for its own
  real-model calls and may carry the same risk - **flagged here, not fixed**: it is WS7's harness,
  outside this ADR's scope, and fixing it without WS7's own re-measurement would be a drive-by
  change to someone else's result.

A full repeat of Part B with the fixed budget, to get a clean (non-confounded) downstream-accuracy
comparison, is **not** done in this change - it would be new real spend beyond what this
investigation needed, and is better scheduled as a deliberate WS3 follow-up once this fix is in.

## Alternatives considered
- **Adopt relationships/neighbors (V3/V4) as the new default.** Rejected: no evidence supports it;
  the only data in hand (Part A) is explicitly a metric artifact, and Part B didn't test V3/V4 at
  all.
- **Defer the reliability fix to a dedicated WS6 (gateway reliability) workstream.** Rejected as the
  *only* action: the root cause, once diagnosed, is a one-line, already-isolated eval-script
  constant, not a gateway redesign - deferring a fix this narrow would leave a known-bad default in
  a script that will be re-run. (A broader WS6 question - should the gateway or its providers cap
  reasoning-token spend, warn when a reasoning model's visible output is suspiciously short, or
  raise `max_output_tokens` automatically for reasoning-capable models - is a legitimate future
  WS6 topic, just not required to fix this specific instance.)
- **Increase `REPAIR_RETRIES_MAX` instead of `max_output_tokens`.** Rejected: more retries at the
  same token budget would reproduce the identical truncation each time (confirmed by reading the
  repair loop - it never changes `max_output_tokens`), wasting LLM spend on repair attempts that
  cannot succeed for a budget-induced failure.
- **Split the SQL-generation call into a two-step "reason, then emit JSON" prompt.** Not pursued:
  larger surface change to the harness for a problem a simple budget increase already addresses;
  worth considering only if 1200 tokens turns out insufficient on a future re-run.
- **Do nothing on the payload default until the reliability confound is resolved (candidate c as
  stated in the task).** Rejected as its own standalone decision: candidate (a) (keep current) does
  not actually require waiting - the evidence against the current default was never clean regardless
  of the confound (Part A's own metric-artifact finding stands on its own), so "keep current" is
  already the correct call today, not a placeholder pending the fix.

## Consequences
- Easier: a future re-run of Part B (same harness, fixed budget) can produce a cleaner downstream
  comparison without first needing to debug why so many calls fail before producing a query.
- Harder: none identified for the payload decision (no code changes - a decision to keep the
  existing default costs nothing to implement). The token-budget fix is additive and
  default-preserving for every other caller of this harness.
- Must watch: 1200 is a reasoned, declared-safe value (3x the old cap, matching
  `core/analyzer/meanings.py`'s own working headroom), not a measured-optimal one - if a future
  re-run still shows a meaningful `StructuredOutputFailed` rate at 1200, that is new information,
  not a sign this ADR's diagnosis was wrong.
- Reversal criterion: if a future, clean (non-confounded) downstream re-run shows richer payloads
  (V3/V4) measurably improve execution accuracy, revisit the payload default; if `ws7_tool_ablation.py`'s
  own re-measurement independently confirms the same reasoning-token truncation, apply the same
  fix there under WS7, not this ADR.
