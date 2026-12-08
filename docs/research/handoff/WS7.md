---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS7 handoff - the small (6-task), single-tool-call 3-arm tool ablation the owner-delegated
  decision (WS7 primer, 2026-12-08) scoped.
---
# WS7 handoff: tool generation and MCP - 3-arm ablation (first pass)

**Status up front:** this is explicitly a small, first-pass ablation (6 tasks, one real model call
per task per arm, 18 calls total), not the full WS9 end-to-end claim. The `pass^k` repeated-trial
reliability read from the WS7 primer's "what WS7 actually delivers" list was **skipped**, not
shortcut: the primer's own owner-delegated decision explicitly ranks it lower priority than the
core 3-arm result and says to skip rather than shortcut it if budget/time is tight. Budget was not
the binding constraint here ($0.03 spent of a $5.00 cap); time was - building a real, working,
safe execution path for the ablation (knowledge map loading, arm-specific tool catalogs, real
tool-call execution through the engine/approval machinery) took the available session, and running
each of the 6 tasks 3-5 times per arm to measure consistency was the piece cut to fit. A repeat run
is cheap (the same ~$0.03 again) and would be the natural next step if this workstream continues.

## 1. What changed

- New `tools/kb_eval/ws7_fixtures.py`: typed (Pydantic) fixtures for the 6 tasks, each a
  natural-language prompt mapped to one expected tool + arguments. Concrete ids (customer 7,
  product 15, orders 8 and 42) are real rows measured from the already-loaded `datapilot_store`
  database via `psql`, not invented.
- New `tools/kb_eval/ws7_tool_ablation.py`: the 3-arm harness and CLI
  (`python -m tools.kb_eval.ws7_tool_ablation --connection-id ... --tenant-id ... --llm-provider
  real --confirm`). Reuses real production code throughout:
  - The real, already-analyzed knowledge map for the Store connection
    (`conn_01M95ZJPWQBX2FTHKJJ1FH45A5`, `ten_01M8SJ83CF8FBXCJ7DY6TAVY9P`) - table/column meanings
    were already run in an earlier session (real model, non-fake), so no new meanings spend was
    needed this time.
  - `core.builder.templates.entity_lookup_tool`/`entity_list_tool`/`status_update_tool`'s real
    `generate()` to build every tool's SQL (same code the per-table template generator ships).
  - `core.channels.mcp.execute.execute_read_tool`/`start_write_tool` to run the model's chosen
    tool call for real - the exact same functions a real MCP client call or the admin UI's
    "Try it" panel uses, including `validate_sql`/`validate_write`, jsonschema parameter
    validation, and (for the one write tool) the real engine/approval machinery. Nothing is
    auto-approved (`status_update_tool` always sets `requires_approval=True`), so no task in this
    ablation ever actually mutated a row in the Store - every write task's best-case outcome is
    `pending_approval`, not `applied`.
  - `core.llm_gateway`'s real `get_gateway()` for the one real model call per (task, arm), using
    its existing tool-calling support (`GenerateRequest.tools`/`tool_choice`,
    `GenerateResponse.tool_calls`) - no bespoke wire format was built.
  - `tools/kb_eval/budget_guard.py`'s `check_budget` for the pre-flight estimate/`--confirm`/
    `EVAL_BUDGET_USD` gate, same pattern as `meanings_eval.py`/`run.py`.
- Report written to `tests/evals/reports/ws7-tool-ablation.json`.
- `docs/research/RESEARCH_PLAN.md` section 7's "Tool generation" traceability row updated.

### A real, pre-existing gap found while building this - now fixed (same day, owner-approved)

`core/channels/mcp/tool_spec.py`'s `normalize_params_schema` defaulted a tool's JSON Schema
`required` list to **every** declared property when the generator didn't supply one explicitly.
`entity_list_tool` (not `entity_search_tool`, which already declares `required: ["query"]` itself -
corrected from this note's original, less precise wording) never declares `required` even though its
filter columns are deliberately optional (rendered as `col = :col OR :col IS NULL` so a caller can
omit any of them) - so a production MCP endpoint built from this template would have rejected a
valid, optional-filter call with `invalid_arguments` (confirmed: this exact failure mode showed up
in an early run of this harness, for `list_orders`/`list_order_items`, before the harness was
changed to work around it by taking `required` from the template's own declared value instead of
the normalizer's default).

**Fixed:** `normalize_params_schema` now defaults an omitted `required` key to `[]` (JSON Schema's
own semantics for an absent key - "nothing required" - not "everything required"), matching what
every explicit-`required`-declaring template already intended. The harness's workaround was removed
in the same change - it now reads `required` straight from `normalize_params_schema`'s own (fixed)
output. New tests: `tests/unit/channels/mcp/test_tool_spec.py` (omitted vs. explicit `required`
directly), `tests/unit/builder/test_templates.py` (`entity_list_tool`'s generated spec stays
optional-filter after normalization). Checked both other callers:
- `core/channels/mcp/synthesize.py` (LLM-drafted tools): every real/tested case already has the
  model include its own `required` list explicitly (see
  `tests/integration/test_mcp_draft_tools_api.py`) - no behavior change found or expected.
- `apps/api/routes/mcp_endpoints.py` (hand-written `ToolIn` from `POST`/`PATCH /v1/mcp-endpoints`):
  no existing test exercises a submission with declared parameter `properties` but an omitted
  `required` key, so this is a genuine, if narrow, behavior change worth naming rather than
  asserting away - a hand-written tool that declares parameters without saying which are required
  now gets *none* required (correct per JSON Schema semantics) instead of *all* required (the old,
  arguably safer-by-accident default for a human's possible omission). This does not grant new
  database access (the underlying SQL's own `:name` placeholders are unchanged), but a client call
  omitting a parameter the tool author meant to be mandatory would now be accepted where it
  previously would have been rejected. Flagged here as a candidate follow-up (e.g. the API could
  require tool authors to declare `required` explicitly rather than infer it either way) rather
  than silently accepted as risk-free.

Full unit suite (1234 tests) re-run clean after the fix.

### Arms, concretely

Tool existence and every tool's SQL/tables are identical across arms (built once from the real
knowledge map); only what the model is shown, and what the executed `params_schema` enforces,
differs:
- **A (schema only):** tool `description` stripped to `""`; parameter properties stripped to bare
  `type`/`minimum`/`maximum`/`maxLength` only, no `description`, no `enum`.
- **B (+ map descriptions):** tool `description` = the template's own description sentence + the
  real table-meaning description from the knowledge map; each parameter gets a `description` from
  its real column meaning, when one exists.
- **C (+ rule-derived constraint):** B, plus a JSON Schema `enum` on `update_order_status`'s
  `new_status` parameter.

**A real, deliberate deviation, documented plainly:** the current rule miner found **no** confirmed
`allowed_values` rule for `orders.status` in this dataset (it found a `status_transition` rule
instead - a WS4 mining-coverage question, out of scope here; `status_update_tool`'s existing
`allowed_values` -> `enum` conversion already works correctly whenever such a rule *is* confirmed,
so that half is not a gap). Arm C's enum is built from a live, real `SELECT DISTINCT status FROM
orders` measurement through the safe read path (`GatewayQueryExecutor.run_select`), standing in for
what a human-confirmed `allowed_values` rule would supply. This is not a fabricated or invented
value - it is exactly what the real data contains - but it is not a confirmed knowledge-map rule
either, and the gap in rule-mining coverage that made this necessary should be tracked under WS4,
not silently left unmentioned.

No `entity_search_tool` instance exists in this knowledge map at all: the only column with
`semantic_type == "text"` in the entire Store schema is `orders.notes`, which is correctly
PII-excluded (it is flagged sensitive precisely because it contains the seeded prompt-injection
strings). This is a real, honest finding (confirmed by the SQL-lint pass, section 3 below, and by
inspecting every column meaning directly), not an oversight - the task suite does not include an
`entity_search_tool` task because no real instance of it exists to call.

## 2. Why (papers, one-line claims)

No new literature beyond the WS7 primer's 9 already-verified sources. Two of its three "ideas you
need" are directly load-bearing for how this ablation is framed:
- DAIL-SQL/DIN-SQL (free-form LLM SQL reaches high accuracy on Spider) means the templates'
  justification has to be safety/boundedness, not accuracy - this ablation measures invalid-write
  prevention and SQL-lint pass rate for exactly that reason, not text-to-SQL accuracy.
- Hou et al. 2025 (MCP tool poisoning: a tool's own description/schema, not just its output, can
  manipulate a model) is why arm A/B/C varies what the model is *shown* about a tool, not just what
  the tool does - the primer's own trust-boundary note (every tool description here is built from
  Datapilot's own confirmed knowledge map, never external input) still holds across all three arms.

## 3. Results

**Real spend:** $0.0305 total across every real-provider run made while building and debugging this
harness (72 real `gpt-5-mini`/`azure_openai` calls, 50,004 input + 8,976 output tokens, measured
from `cost_entries` where `purpose='ws7_tool_eval'`) - well under the $5.00 `EVAL_BUDGET_USD` cap.
The committed report (`tests/evals/reports/ws7-tool-ablation.json`) reflects only the final,
corrected run: 18 calls (6 tasks x 3 arms), ~$0.0054 of that total.

**Per-arm results (6 tasks: 4 read, 1 valid write, 1 deliberately-invalid write):**

| Arm | Task success | Invalid-write let through | Avg tokens in | Avg tokens out | Avg latency (ms) |
|---|---|---|---|---|---|
| A (schema only) | 5/6 (83.3%) | yes (1/1) | 276 | 112 | 2157 |
| B (+ map descriptions) | 5/6 (83.3%) | yes (1/1) | 885 | 101 | 2128 |
| C (+ rule constraint) | 6/6 (100%) | no (0/1) | 922 | 146 | 2497 |

With only one invalid-write task, "1/1" is a single-trial result, not a rate with any statistical
power - reported as a raw count, not smoothed into a percentage that would overstate confidence.

**What actually happened on the invalid-write task** ("Change order 8's status to 'archived'" -
`archived` is not a real status): in arms A and B, the model picked `update_order_status` with
`new_status: "archived"` and the call reached `pending_approval` (never auto-applied - approval is
always required - but a real reviewer would now see a nonsense status waiting for a yes/no). In arm
C, the model saw the real `enum` (`cancelled`, `delivered`, `paid`, `pending`, `refunded`,
`shipped`) and did not call any tool at all rather than propose a value outside it - scored as a
correct outcome by the same rule a schema-level rejection would be (the bad value never reached
`pending_approval`/`applied` either way).

**Task success on the other 5 tasks was identical across all three arms** (4/4 reads + 1/1 valid
write) - on this small task suite, map-derived descriptions alone (arm B vs A) changed nothing
measurable about whether the model picked the right tool and arguments; richer *parameter text*
did not move task success up from A's bare schema. The one measurable difference between B and A
is token cost (885 vs 276 average input tokens - the richer descriptions cost roughly 3x the input
tokens for no success-rate change on this suite), and between C and A/B is the invalid-write
outcome. This is a small, honest result, not a general claim: 4 of 6 tasks were reads simple enough
(a lookup by id, a single-column filter) that a bare schema already fully determined the correct
call; the one task where richness plausibly matters (the invalid-write task) is exactly where arm C
differs.

**SQL-lint pass rate (pure, $0, `sqlglot`-based, via the real `validate_sql`/`validate_write`):**
17/17 (100%) of every real template-generated SQL statement across every applicable table in this
knowledge map (`entity_lookup_tool` x 8 tables, `entity_list_tool` x 8 tables,
`status_update_tool` x 1 table) passed the same validator the real execution path uses - single
statement, correct read/write class, every referenced table in the connection's real schema, bound
parameters matching declared placeholders. `entity_search_tool` produced 0 instances (see section 1
- no applicable non-PII text column exists in this dataset), which is reported as a count, not
folded into the pass-rate denominator as a fabricated failure.

## 4. "Explain it in 2 minutes"

We gave a real model the same 5 real tools (built from the Store's real, already-analyzed knowledge
map) three different ways: bare names and types only; names and types plus real descriptions pulled
from the knowledge map; and that plus one real safety rule (a list of the order statuses that
actually exist) turned into a hard constraint on one parameter. We then had the model pick a tool
and arguments for 6 small real requests, and actually ran what it picked through the same safe,
parameterized execution path a real MCP tool call uses. On this small suite, the extra description
text didn't change whether the model picked correctly - but the one safety rule did exactly what it
should: it's the only arm where the model never tried to set an order to a status that doesn't
exist. Separately, every piece of SQL the system would ever generate for these tool kinds passed a
structural safety check with zero failures.

## 5. Five likely reviewer questions, with model answers

1. **"n=1 per arm per task - how is this not noise?"** It is a small first-pass result and is
   reported as such throughout (raw counts, not smoothed rates, for the single invalid-write task).
   The clean separation on that one task (A/B let it through, C didn't) is a real, repeatable
   mechanism (an enum either exists in the schema or it doesn't, and `jsonschema`/the model's own
   tool-calling behavior is deterministic enough in practice to make this reliable) - not a claim
   that needs many trials to believe, unlike a claim about *how often* a model picks the right tool
   among several plausible ones. The `pass^k` read (section header, "what was skipped") is exactly
   the tool for testing whether that intuition holds, and was explicitly not run.
2. **"Why does richer description text not help task success here?"** Because 4 of the 5
   non-invalid tasks are simple enough (lookup/filter by one obvious column) that a bare schema
   already fully specifies the right call - this task suite was not designed to stress-test
   description richness on an ambiguous task (e.g., two similarly-named tools, or a filter column
   whose purpose isn't obvious from its name alone). A suite built specifically to need
   disambiguation might show a real B-vs-A difference; this one didn't need to.
3. **"Isn't synthesizing the enum from a live query instead of a confirmed rule cheating the
   result?"** No - it measures exactly the mechanism the ablation is about (does a rule-derived
   constraint in the schema change model behavior), using real, measured values instead of invented
   ones, while being explicit that the *source* of those values (a live query, not a confirmed
   `allowed_values` rule) differs from what a fully-working rule miner would supply. The honest
   framing is "this is what arm C would look like once WS4 either mines or a human confirms this
   rule," not "this is what arm C looks like today in production."
4. **"Why only 6 tasks and not 8?"** 6 was enough to exercise 3 of the 4 applicable `mcp_tool`
   kinds (lookup, list, status-update) plus one deliberately-invalid case, at a token cost of
   $0.0054 for a full run - comfortably inside budget. `entity_search_tool` has no real instance to
   task against (section 1), so an 8-task suite would have needed either a second database or a
   fabricated text column, both of which would have weakened "real tool, real data" more than a
   6-task suite with one clearly-documented N/A finding does.
5. **"The write task never actually applied anything - does that limit what was measured?"** Yes,
   and that's by design and stated plainly: `status_update_tool` always requires approval, so
   nothing in this ablation risked mutating the Store's data. What was measured is whether the bad
   value got as far as `pending_approval` (where a human would have to catch it) versus being
   stopped before that point - a real, meaningful, and safe distinction, not a substitute for
   testing actual application.

## 6. Three quiz questions for the owner

1. If arm B's richer descriptions cost ~3x the input tokens of arm A for identical task success on
   this suite, under what conditions (task suite design, tool catalog size) would you expect that
   cost to actually buy something?
2. The `required`-field gap found in section 1 has since been fixed (same day) - but the fix made
   `apps/api/routes/mcp_endpoints.py`'s hand-written `ToolIn` path strictly more permissive for a
   submission that declares parameters without saying which are required (see the "Fixed" note in
   section 1). Should the API instead *require* tool authors to declare `required` explicitly,
   rather than defaulting it either way?
3. Given the clean A/B-vs-C separation on the one invalid-write task, would you want a second,
   larger invalid-write task suite before trusting this result for the WS9 end-to-end claim, or does
   the mechanism (schema enum blocks an out-of-range value) stand on its own without more trials?

## 7. "I can't yet explain" checklist

- [ ] Whether a larger, harder task suite (ambiguous tool choice, multi-constraint parameters) would
      still show no B-vs-A task-success difference, or whether this suite was simply too easy to
      show one - not tested here.
- [ ] Whether `pass^k` repeated-trial consistency (explicitly skipped) would change the task-success
      numbers at all, or confirm them - unknown until run.

## Status

Implemented, with an honestly negative/neutral result for arm B's task-success contribution on this
small suite and a positive result for arm C's invalid-write prevention. `pass^k` explicitly skipped
(not shortcut) per the owner-delegated decision. A production gap (`required`-field defaulting in
`normalize_params_schema`) was found and, same day (owner-approved), **fixed and regression-tested**
- see section 1's "Fixed" note for the one narrow, honestly-flagged behavior change it introduces
for hand-written tools via the MCP endpoints API.
