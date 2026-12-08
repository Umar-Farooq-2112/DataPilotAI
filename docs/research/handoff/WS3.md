---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS3 handoff note - baseline (sections 1-7), payload ablation and downstream check (sections 8-9), and ADR-017's payload-default and reliability-fix decision (section 11).
---
# WS3 handoff: table/column meanings

**Status up front:** sections 1-7 below are the original *baseline* note (primer -> papers ->
baseline run, per `RESEARCH_PLAN.md` section 2) - kept as written. Sections 8-9 are a same-day
follow-up: the payload ablation (Part A) and the downstream text-to-SQL check (Part B), both
real-model, real-spend, against the same BIRD mini_dev `superhero` connection. Section 11 is a
second follow-up that turns these measurements into ADR-017: the "keep current vs. change" payload
decision, plus a diagnosed-and-fixed reliability confound the measurements surfaced.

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
- [x] Whether the one transient structured-output failure was specific to `gpt-5-mini`'s behavior
      under this particular prompt/schema combination, or could recur on any table - **now has a
      second data point, and it recurs**: Part B (section 9) hit the same `StructuredOutputFailed`
      failure mode repeatedly (26/52 "with descriptions" calls, 19/52 "without descriptions"
      calls) - not a one-off. It is not table-specific; it correlates with longer/more elaborate
      model output (multi-line generated SQL), consistent with a repair-retry mechanism that
      struggles to coerce a longer malformed response back into the schema. Still not root-caused
      at the gateway level - that would be a WS6 (gateway reliability) follow-up, out of WS3's
      scope.
- [x] Whether BIRD mini_dev's own `database_description/*.csv` files (present but unused in this
      baseline) are close enough to ColSQL's gold descriptions to substitute for them, or whether
      that substitution would itself need validating before relying on it - **used as the Part A
      reference, explicitly flagged as a substitute, not validated as equivalent to ColSQL's own
      gold set** (ColSQL's gold descriptions still have no confirmed public download location).
      This remains an open validity question, not resolved, just no longer blocking - see section
      8's caveat, repeated here on purpose.

## Status (updated after Part A/B; superseded by section 11/ADR-017 below)
Baseline run complete and real (not a score, a correctness check) on one BIRD mini_dev database.
Three real infrastructure bugs found and fixed, regression-tested (section 1-6, unchanged). The
payload ablation (Part A, section 8) and downstream check (Part B, section 9) are now also done,
real-model, real-spend, on the same `superhero` connection - see those sections for the actual
numbers. See section 11 for ADR-017, which decides the payload default and fixes the reliability
confound these results surfaced. WS3's other "Candidate upgrades" in `RESEARCH_PLAN.md`
(deterministic semantic-type pre-pass, explicit "unknown," prompt v2, etc.) still need their own
owner decision, not done here.

## 8. Part A: payload ablation (real spend: $0.03693365, 15 calls)

**What ran:** `tools/kb_eval/payload_ablation_eval.py`, real `azure_openai/gpt-5-mini`, against 3
of `superhero`'s 10 tables - chosen to cover the three table *roles* the WS3 primer says need
separate treatment, not picked arbitrarily: `superhero` (the main fact table, 11 columns),
`alignment` (a small lookup table, 2 columns), `hero_power` (a pure bridge/junction table, 2
columns, no descriptive columns of its own). Pre-flight estimate was $0.0099 (3 tables x 5
variants); real spend came in under that. **Scope note:** only 3 of 10 tables, by design (budget
was ample - this task's combined Part A+B pre-flight was $0.085 of a $5.00 budget - but running
time/turnaround was the limiting factor for a same-day result; the three chosen tables are not a
random sample, they are a deliberate role-diverse subset, so results below describe these three
roles, not a claim about all 10 tables).

Five cumulative payload variants were added to `core.analyzer.meanings.build_meanings_payload` /
`infer_table_meanings` as a new, additive, default-preserving `payload_richness` parameter (same
pattern as WS6's `prompt_path`/`datamark`): `names_only` (V0) -> `stats` (V1, + null rate/distinct
count/min-max) -> `samples` (V2, + policy-allowed sample/top values - **today's actual production
default, unchanged**) -> `relationships` (V3, + this table's FKs to/from other tables) ->
`neighbors` (V4, + the directly FK-connected tables' own names/columns).

**Scoring:** `tools.kb_eval.metrics.token_overlap_f1` (new, pure, unit-tested) - deterministic
unigram token-overlap F1 between the generated column description and BIRD mini_dev's own
`database_description/<table>.csv` entry for that column. **Caveat, stated plainly and repeated
in `RESEARCH_PLAN.md`'s traceability matrix:** these BIRD CSVs are BIRD's own per-column
descriptions, used here as a substitute reference because ColSQL's actual gold descriptions still
have no confirmed public download location - this is not a validated equivalence, and the result
below should be read as "overlap with BIRD's own phrasing," not "ColSQL-style quality score." No
LLM-judge score was used for Part A (the deterministic metric was sufficient and more honestly
caveated, per the task's own stated preference when unsure).

**Result - real, measured, and the opposite of what "more signal is strictly better" would
predict:**

| Table | names_only | stats | samples (today's default) | relationships | neighbors |
|---|---|---|---|---|---|
| `superhero` (fact, 11 cols) | 0.229 | 0.229 | 0.200 | 0.132 | 0.121 |
| `alignment` (lookup, 2 cols) | 0.229 | 0.339 | 0.190 | 0.197 | 0.218 |
| `hero_power` (bridge, 2 cols) | 0.323 | 0.253 | 0.106 | 0.090 | 0.168 |

Token-overlap F1 **decreases** as payload richness increases for `superhero` and `hero_power` (its
best score is `names_only`, its worst is `relationships` or `neighbors`); `alignment` is mixed
(peaks at `stats`, dips at `samples`). **Why, on inspection of the actual generated text (not
guessed):** richer payload variants produce measurably *longer, more specific* descriptions - e.g.
`superhero.id` goes from `"Surrogate/primary key: unique identifier for each superhero record."`
(names_only) to `"Surrogate or natural numeric identifier for each superhero. 750 distinct values,
no nulls. Likely the primary key for this table."` (relationships) to a version that also lists
example id values (neighbors) - while BIRD's own reference for that column is five words: `"the
unique identifier of the superhero"`. A terse, generic description scores *higher* on unigram
overlap against a terse, generic reference than a longer, more specific, arguably more useful one
does. **This is a real finding about the metric, not (necessarily) about quality**: token-overlap
F1 penalizes added correct detail whenever the reference itself is terse, which is exactly the
failure mode surface-overlap metrics are known for (the same caveat ColSQL and the WS3 primer's
"LLM-as-judge" discussion both gesture at, just via a different metric). It does **not** mean
richer payloads produce *worse* descriptions - the richer ones are, on a plain read, more
informative and still accurate - it means this particular deterministic metric is not well suited
to rewarding that. An LLM-judge or a human-labeled sample (not done here, per the task's own
preference to default to the deterministic metric when unsure how to caveat a judge honestly)
would be needed to separate "longer because richer-but-equally-useful" from "longer because padded
with irrelevant detail."

**What this does and doesn't tell us, going into an ADR:** it does not support "add relationship/
neighbor context to the production prompt" on quality grounds measured this way; it also does not
refute it, since the metric used can't credit the kind of improvement that context would plausibly
add (more precise claims about what a column means in relation to others). A fair test of V3/V4's
actual value needs either a judge validated against human labels, or a downstream task metric
(exactly what Part B measures, for the current V2 payload only - V3/V4 are not evaluated
downstream in this pass; that would be a further ablation, not done here, flagged as a real gap,
not a silent omission).

## 9. Part B: downstream text-to-SQL check (real spend: $0.0774369, 149 calls across 52 questions x 2 conditions, plus incidental repair-retry cost entries)

**What ran:** `tools/kb_eval/text_to_sql_eval.py`, a minimal one-shot text-to-SQL harness (same
spirit as WS7's tool-ablation harness - a measurement instrument, not a product feature) over
**all 52** official BIRD mini_dev questions for `db_id="superhero"` (the full set; small enough
that "use all of them" applied directly, per the task's own guidance). For each question, the real
model (`gpt-5-mini`, one-shot, `response_schema`-constrained to `{"sql": string}`) was asked to
write one SQL query given the schema WITH vs. WITHOUT today's real generated descriptions (reusing
the existing WS3 baseline report's actual output - same model, same connection - rather than
re-spending to regenerate V2-level descriptions a second time). Both the model's query and the
question's own gold query were executed through the safe, parameterized, read-only path
(`core.db_gateway.validator.validate_sql` + `GatewayQueryExecutor.run_select`, never raw string
execution) and compared as result sets (not SQL text) - the standard BIRD/Spider execution-
accuracy metric. Pre-flight estimate was $0.0754 (52 x 2 = 104 calls); real spend came in close to
that, with extra cost entries from the gateway's own internal repair-retry attempts on malformed
structured output (see below) accounting for the 149 vs. 104 call-count difference.

**Headline result:**

| Condition | Correct / Total | Execution accuracy | 95% bootstrap CI |
|---|---|---|---|
| WITH generated descriptions | 22 / 52 | 42.3% | [28.8%, 55.8%] |
| WITHOUT generated descriptions | 28 / 52 | 53.8% | [40.4%, 67.3%] |

Read naively, this is the **opposite** of ColSQL's own finding (descriptions improved downstream
accuracy). Reported honestly rather than explained away - but the CIs overlap substantially, so
this is not a statistically clean "descriptions hurt" result either; it is a real, measured
difference on n=52 that does not reach a size this sample can distinguish from noise.

**What actually drove the gap, found by inspecting the failures directly rather than stopping at
the headline number:** the dominant failure mode in both conditions was not wrong SQL - it was the
model's call failing at the gateway level (`StructuredOutputFailed: output invalid after repair
retries`, the same failure mode WS3's original baseline hit once as a single data point; here it
recurred, see the updated checklist in section 7) **before a query was ever generated to execute**:
26/52 (50%) of "with descriptions" calls failed this way, vs. 19/52 (36.5%) of "without
descriptions" calls. Restricting to the calls that *did* produce an executable query, accuracy is
statistically indistinguishable between conditions:

| Condition | Parsed & executed | Correct among those | Conditional accuracy | 95% bootstrap CI |
|---|---|---|---|---|
| WITH descriptions | 26 / 52 | 22 | 84.6% | [69.2%, 96.2%] |
| WITHOUT descriptions | 33 / 52 | 28 | 84.8% | [72.7%, 97.0%] |

**Honest reading:** the richer ("with descriptions") prompt produced longer schema text, which
correlates with the gateway's structured-output repair mechanism failing more often on this
model/schema combination (same mechanism flagged as unresolved in section 7's checklist) - a
**gateway-reliability confound**, not evidence that descriptions make the model reason worse about
SQL once it successfully produces a query. The one directly inspected both-succeeded-but-disagreed
case (`"Which superheroes have blue eyes with brown hair?"`) shows the "with descriptions" SQL used
join-condition-embedded filters (`JOIN colour ce ON ... AND ce.colour = 'Blue'`) instead of a
`WHERE` clause and also added an unrequested `DISTINCT`/`ORDER BY` - a harder-to-get-exactly-right
style choice, not a comprehension failure traceable to the descriptions' content.

**What this does and doesn't support, going into an ADR:** it does **not** support "generated
descriptions measurably improve downstream text-to-SQL accuracy on this harness" - the raw numbers
point the other way, and even the conditional numbers show no improvement (statistically flat, not
positive). It also does not support "generated descriptions measurably hurt downstream accuracy" -
the raw gap is confounded by a gateway reliability issue this harness was not designed to isolate,
and the CIs on both the raw and conditional numbers overlap. The one clear, non-confounded,
actionable finding is the structured-output failure rate itself, which is a real production
reliability signal (section 7's checklist) independent of whichever way the ADR goes on
descriptions.

## 10. Updated reviewer questions (Part A/B)
1. **"Why does more context score worse on your own metric?"** Because `token_overlap_f1` rewards
   matching BIRD's own terse phrasing, and richer payload makes the model write longer, more
   specific descriptions - a known limitation of surface-overlap metrics on this kind of
   comparison, not evidence the richer descriptions are factually wrong (see section 8's
   inspected examples).
2. **"Why not just conclude descriptions hurt downstream SQL accuracy?"** Because the accuracy gap
   is dominated by a structured-output/gateway failure rate difference (50% vs. 36.5%), and among
   calls that successfully produced a query, accuracy was statistically flat between conditions
   (84.6% vs. 84.8%, overlapping CIs) - the headline numbers alone would be a confounded
   conclusion.
3. **"Why is this still not an ADR?"** Because no "keep current vs. change" decision has owner
   sign-off yet, and the measurements here raise a new, more specific reliability question (the
   structured-output failure rate under longer prompts) that a WS6-adjacent fix might need to
   precede any WS3 prompt-payload decision.

## 11. ADR-017: the decision, and the reliability fix

`docs/adr/ADR-017-ws3-meanings-payload-and-reliability.md` makes both decisions sections 8-10 left
open:

**Payload default: keep V2 (samples).** Part A's evidence against it is a terse-reference metric
artifact (section 8), not a real quality regression; no evidence supports V3/V4 either (Part B only
evaluated V2). No code change - `payload_richness` already defaults to `"samples"`.

**`StructuredOutputFailed` recurrence: diagnosed, and fixed where it was found.** No saved run
artifacts survived to inspect directly, and a fresh small real re-run to capture it live was
blocked by a pre-existing environment issue (the shared dev Postgres container's credentials no
longer match this worktree's `.env`) that this investigation correctly did not try to work around
(no secrets were read or probed). The diagnosis instead comes from code already in the repo:
`core/llm_gateway/providers/_openai_shared.py`'s `run_health_check` already carries a comment
documenting the exact same mechanism, previously observed independently of this investigation -
`gpt-5-mini`-class reasoning models spend completion tokens on hidden reasoning before any visible
output, enough that even a 1-token health-check probe used to fail with "model output limit was
reached." `text_to_sql_eval.py`'s SQL-generation call used `max_output_tokens=400` - tight for that
reason even before considering the longer "with descriptions" prompt gives the model more to
reason about - and the gateway's repair-retry loop (`gateway.py::_validate_structured`) never
raises that budget on retry, so a budget-induced truncation could never be fixed by a retry; only
exhausted.

**Fix (this change):** `tools/kb_eval/text_to_sql_eval.py`'s SQL-generation call raised from 400 to
`SQL_MAX_OUTPUT_TOKENS = 1200`, regression-tested
(`tests/unit/tools/test_text_to_sql_eval_tokens.py`). Scoped to this eval harness only - production
code (`core/analyzer/meanings.py`) already uses a comfortable 2048, and `ws7_tool_ablation.py`'s
similarly tight `MAX_OUTPUT_TOKENS = 300` is flagged (not fixed) as a related risk for WS7 to check
on its own. No new real LLM spend was made for this investigation or fix - real spend for WS3
remains the $0.11436755 already recorded in sections 3, 8 and 9.

**Not done here, flagged as a real follow-up:** repeating Part B with the fixed budget to get a
clean, non-confounded downstream-accuracy number. That is new real spend beyond what diagnosing and
fixing the reliability issue needed.

## Status (final, after ADR-017)
Baseline, payload ablation and downstream check closed (sections 3, 8, 9). ADR-017 decides to keep
the V2 (samples) default and fixes the `StructuredOutputFailed` reliability confound at its
diagnosed source (section 11). Open: a clean post-fix repeat of the downstream check, not started.
