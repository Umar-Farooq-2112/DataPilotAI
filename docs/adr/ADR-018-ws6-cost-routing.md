---
status: proposed
owner: research
last_reviewed: 2026-12-10
purpose: Decision record for WS6 item 3 - whether to replace today's single-tier ("mid" only) routing for analyzer calls with a small-first cascade, now that a real second tier (the "luna" Azure deployment) exists to measure against.
---
# ADR-018: keep single-tier ("mid") routing for `infer_table_meanings`; do not adopt the measured small-first cascade as implemented

**Status:** proposed (owner-delegated scope, per the WS6 primer's 2026-12-08 decision that item 3
was blocked only on provisioning a second real tier - unblocked 2026-12-09)
**Date:** 2026-12-10
**Decided in:** this ADR (baseline run below; no separate SPEC - a negative result, documented
honestly per `RESEARCH_PLAN.md`'s "a spec may be implemented with a negative or neutral result"
rule, is itself the deliverable for item 3)

## Context
`docs/research/primers/WS6-gateway-security.md` named three possible routing/cascade shapes from
the literature already verified in `docs/research/papers/` - FrugalGPT's (2023) per-query
cascade (cheap model first, escalate on a cheap check), RouteLLM's (2024) and BARGAIN's (2025)
upfront classify-then-route (no cascade latency, but needs labeled training data this project has
none of for this task) - and left picking a shape and measuring it as item 3, explicitly blocked
until a second real tier existed. `luna` (an Azure deployment, `gpt-6-luna` on the `small` tier,
`gpt-5-mini` on the `mid` tier after the original `azure` resource's key was found expired and
rotated to this one) now exists and is live (verified with real calls).

**Shape chosen for this baseline, and why:** the per-query cascade (FrugalGPT-style), because it
needs no upfront classifier or training data - it fits directly into
`infer_table_meanings`'s existing synchronous, per-table call pattern. The escalation check was
made deliberately free: the model's own self-reported `confidence` field (already part of
`RESPONSE_SCHEMA`, already paid for in the one call) plus a structural completeness check (every
column got a non-empty description) - escalate to `mid` only if either looks bad. No extra LLM
judge call, which would defeat the point of routing to a cheaper tier at all.

**Real baseline run** (`tools/kb_eval/cost_routing_eval.py`, real spend, `--confirm`-gated,
estimated $0.0099 upper bound, actual $0.0126; `datapilot_store` dev-split connection, 5 tables -
`customers`, `order_items`, `order_status_history`, `orders`, `payments`;
`tests/evals/reports/ws6-cost-routing-baseline-2026-12-09.json`):

| Table | mid latency (ms) | small latency (ms) | small's self-reported confidence | token-overlap F1 (small vs. mid) | escalated? |
|---|---|---|---|---|---|
| customers | 9,932 | 6,138 | 0.98 | 0.308 | no |
| order_items | 8,369 | 5,159 | 0.97 | 0.471 | no |
| order_status_history | 10,884 | 4,989 | 0.97 | 0.376 | no |
| orders | 12,714 | 6,125 | 0.96 | 0.324 | no |
| payments | 9,559 | 4,989 | 0.96 | 0.404 | no |

Token totals across the 5 tables: `mid` 5,891 input / 6,010 output tokens, $0.01263 (priced,
`model_prices` has a row for `azure_openai`/`gpt-5-mini`); `small` 5,891 input (identical payload,
as expected - the comparison is fair) / 2,402 output tokens. At the time of the run, `small` had
no `model_prices` row (the live ledger recorded $0.00 for the honest reason that no price was
configured, not a measured "free" - `tools/kb_eval/cost_routing_eval.py`'s report carries
`real_input_tokens`/`real_output_tokens` precisely so this wasn't silently read as free).

**Price added 2026-12-10**, verified against OpenAI's own official docs
(`developers.openai.com/api/docs/models/gpt-6-luna.md` and `.../api/docs/pricing.md`, Standard
tier, short context): input $0.10/1M tokens, cached input $0.01/1M, output $0.50/1M - this is
OpenAI's direct-API price; Azure parity is assumed for this deployment, not independently
confirmed against an Azure-specific price sheet. Inserted as a real `model_prices` row
(`provider_kind="azure_openai", model="gpt-6-luna"`), so new real calls through `small` will be
priced going forward. Recomputed from the already-recorded real token counts above (not a new
spend): `small`'s 5,891 input / 2,402 output tokens -> **$0.00179**, against `mid`'s real
$0.01263 for the same 5 tables - an ~86% dollar reduction, consistent with the token-count
reduction already measured. This dollar figure does not change the decision below: the savings
were already known to be real from the token counts; what's missing is a safety net for them, not
a price.

## Decision
**Keep single-tier (`mid`-only) routing for `infer_table_meanings` in production. Do not adopt
the small-first cascade shape as implemented and measured here.**

The reason is not cost or latency - both favor the cascade (small's output tokens are 40% of
mid's; small's latency is 40-55% lower on every one of the 5 tables). The reason is that **the
escalation check provides no real safety net**: `small`'s self-reported `confidence` was 0.96-0.98
on every single table - uniformly high, never close to the 0.6 threshold - while the actual
content overlap with `mid`'s output (`token_overlap_f1`) was 0.31-0.47, meaning roughly half to
two-thirds of `small`'s wording diverges from what `mid` would have produced for the same table.
A cheap check that never fires regardless of how much the output actually diverges is not a
cascade with a quality floor, it is single-tier-on-`small` wearing a cascade's name. This is
exactly the primer's own warned-against misconception ("routing to a cheaper model is a quality
cost accepted for savings") happening in practice: RouteLLM's and BARGAIN's premise is a *measured*
minimum-quality target, not a hope that a cheap check is close enough - and this baseline shows a
naive confidence-only check is not close enough.

Whether the F1 divergence itself is a real quality problem (vs. `small` simply writing equally
correct descriptions in different words - `mid`'s own output is a baseline, not a validated gold
reference, same honesty standard as WS3's `meanings_eval.py`) is **not settled by this ADR** -
answering that needs owner-labeled quality judgments on a sample of `small`'s descriptions, not
assumed from the F1 number alone. What *is* settled is that the escalation mechanism as designed
cannot distinguish the two cases, which is sufficient on its own to reject shipping it.

## Alternatives considered
- **(a) Ship the cascade as measured, confidence-threshold escalation.** Rejected: the measured
  escalation rate was 0/5 (0%) despite F1 divergence on every table - the mechanism never
  protects against the very divergence it exists to catch. Shipping this would be equivalent to
  silently switching production to `small`-only without ever having decided to.
- **(b) Raise the confidence threshold closer to 1.0, or add the structural check's own stricter
  bound.** Not adopted without more measurement: the self-reported confidence values cluster so
  tightly (0.96-0.98) that there is no daylight between "most divergent" (customers, F1 0.308) and
  "least divergent" (order_items, F1 0.471) in the confidence signal itself - a higher threshold
  on this exact 5-table sample would either never fire (same failure) or always fire (no cascade
  benefit at all), and distinguishing which needs more tables, not a guessed cutoff.
- **(c) RouteLLM/BARGAIN-style upfront classify-then-route.** Rejected for now, not because it's
  wrong, but because both require labeled training data (query-difficulty or quality labels this
  project doesn't have for the analyzer-meanings task) that would need to be built before any
  variant could be measured - a larger, separate piece of work than this ADR's scope, worth
  revisiting if a labeled sample gets built for another reason (e.g. the owner-labeling WS6's
  primer already calls for on PII/injection evals could be extended to meanings quality too).
- **(d) Keep single-tier `mid`-only (status quo).** Chosen. Gives up the measured latency/token
  savings, but ships nothing whose safety mechanism is demonstrably non-functional.

## Consequences
- Easier: no change to production routing or `core/analyzer/meanings.py`'s default behavior - the
  `tier`/`purpose` parameters added for this eval both default to today's only behavior, so this
  ADR's "no" has zero blast radius on anything currently running.
- Harder / must watch: the real savings on the table (40%+ latency, 60% fewer output tokens) are
  real money and real responsiveness left unclaimed until a better escalation signal exists - this
  should not be forgotten as "WS6 tried routing and it didn't work," it specifically means "this
  escalation check didn't work," which is a narrower and more fixable finding.
- Resolved during this ADR: `small` (`gpt-6-luna`) now has a real `model_prices` row (added
  2026-12-10, verified against OpenAI's official docs, Azure parity assumed) - the dollar
  comparison above is now complete for this baseline.
- Reversal criterion: if a future measurement (more tables, and/or an owner-labeled quality sample
  resolving whether the F1 divergence is a real defect or harmless rewording) finds either (i) a
  escalation signal that actually correlates with divergence, or (ii) that the divergence doesn't
  matter for the product's actual use of these descriptions, revisit this decision - the cost/
  latency case for routing is real and already measured, only the safety mechanism failed here.

## Real-run evidence
`tools/kb_eval/cost_routing_eval.py` (real spend, `--confirm`/`EVAL_BUDGET_USD`-gated, same
discipline as `meanings_eval.py`/`injection_eval.py`); `tests/evals/reports/ws6-cost-routing-
baseline-2026-12-09.json` holds the exact per-table numbers in the table above, plus
`spend_by_purpose` (real `cost_entries` sums, tagged `ws6_cost_eval.mid`/`ws6_cost_eval.small`,
attributed separately so neither variant's spend is estimated from the other).
`tests/unit/llm_gateway/test_sql_route_source_provider_fallback.py` covers an unrelated real bug
found while running this baseline (see `core/llm_gateway/sql_ports.py`'s `SqlRouteSource.provider`
fix, same commit): a candidate provider that fails to build (missing secret) was crashing the
whole `gateway.generate()` call instead of falling back to the tier's next candidate - fixed, not
part of this ADR's own decision, but found by it.
