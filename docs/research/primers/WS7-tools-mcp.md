---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: Plain-language primer on WS7 (tool generation and MCP) before any WS7 code changes.
---
# WS7 primer: tool generation and MCP

## Why this workstream exists
`core/builder/templates/` already generates a small, fixed set of tool kinds
(`entity_list`, `entity_lookup`, `entity_search`, `status_update`, `anomaly_watch`) with
parameterized `:name` SQL, built from the knowledge map (non-rejected items, confirmed rules only),
PII columns excluded. WS7 measures whether the knowledge map (table/column meanings from WS3,
confirmed rules from WS4) actually makes these generated tools *better* - more successful at real
tasks, with fewer invalid or unsafe writes - rather than assuming a richer map is automatically a
better tool.

## The three ideas you need

**1. Free-form SQL generation can be made accurate - the case for templates has to be safety,
not accuracy.** DAIL-SQL (Gao et al. 2024) and DIN-SQL (Pourreza and Rafiei 2023) both show
LLM-generated free-form SQL can reach high execution accuracy (86.6% and 85.3% on Spider
respectively) with the right prompting. That means Datapilot's template-based design (fixed tool
shapes, parameterized SQL, no free-form generation) can't be justified by "LLMs are bad at writing
SQL" - it has to be justified by bounded blast radius and no injection surface, which is a
different, testable claim (WS7's own eval: invalid-write rate, SQL-lint pass rate) from accuracy.

**2. Benchmark accuracy overstates real-world readiness by a lot.** Spider 2.0 (2024/2025) reruns
the same kind of task against real enterprise databases (1,000+ columns, real metadata sprawl) and
watches accuracy collapse from 86.6% (Spider 1.0) to ~21% for the best tested agent - a sharp
reminder that WS7's own Store-DB ablation, however carefully measured, is one database's result,
not a universal one.

**3. A tool is a potential attack surface by what it's capable of, not just by its output.**
Hou et al.'s MCP threat taxonomy (2025) names "tool poisoning": a malicious tool's own *description
and parameter schema* (not its runtime output) can manipulate a model's decisions - which means
"PII columns excluded, parameterized SQL only" protects the data path, but the tool
descriptions/schemas being generated also need to be trusted content, which they are here (built
from Datapilot's own confirmed knowledge map, not an external server) - but that trust boundary is
worth naming explicitly, per OWASP's "Excessive Agency" entry (functionality/permissions/autonomy
each need their own bound, not one combined assumption of safety).

## What WS7 actually delivers
1. The three-arm ablation already specified: same agent and tasks over the Store DB with
   (A) schema only, (B) plus map descriptions, (C) plus rule-derived constraints - measuring task
   success, wrong/invalid writes, invalid-parameter rejection, tokens, latency.
2. SQL-lint pass rate via `sqlglot` (read/write class, parameterization, no multi-statement) as a
   structural safety check independent of task success.
3. A reliability read using tau-bench-style repeated-trial consistency (`pass^k`), not just
   single-trial success, since Yao et al. (2024) show single-shot success can hide real
   inconsistency.
4. A named trust-boundary check (informed by Hou et al. and OWASP) that generated tool
   descriptions/schemas only ever derive from Datapilot's own confirmed knowledge map, never from
   unvalidated external input, as the thing that makes "PII excluded, parameterized SQL" actually
   sufficient rather than merely necessary.

## Common misconceptions
- "Templates exist because LLMs can't write good SQL." DAIL-SQL and DIN-SQL directly contradict
  this - the real argument for templates is safety/boundedness, and WS7's eval should be framed and
  reported that way, not as an accuracy contest Datapilot's templates would likely lose on raw
  flexibility.
- "If task success improves with a better map, invalid-write rate will also improve for free."
  These are measured as separate axes in the ablation for a reason - a richer map could plausibly
  help an agent pick the *right* tool more often while having no effect on whether a wrong tool call
  (once made) still gets blocked by lint/parameterization; don't assume one metric predicts the other.
- "MCP's security problems are about untrusted tool output." Hou et al.'s "tool poisoning" is about
  untrusted tool *descriptions/metadata* - a different vector. Since Datapilot's own MCP endpoints
  generate descriptions internally rather than federating an external server's, this specific threat
  is structurally mitigated today - worth stating as "mitigated by design," not "doesn't apply,"
  since a future federated/multi-tenant MCP setup could reopen it.

## Scope note (before any implementation)
The three-arm ablation (item 1) is itself the central WS9 claim one level early - it needs a task
suite over the Store DB and an agent harness, both real design decisions with cost (LLM calls per
arm per task) under the same `EVAL_BUDGET_USD` gate as every other workstream. Building a
representative task suite (what counts as a "task" on the Store DB, what counts as success) is a
judgment call best made with the owner, not guessed at alone - this primer and the verified paper
notes are intentionally as far as WS7 went without them, matching the same boundary already used
for WS0/WS1/WS3/WS4/WS6.


**Decision (owner-delegated, 2026-12-08):** build a small (5-8 task), single-tool-call task suite
over the existing Datapilot Store (small scale; schema and entities already known from its own
`ground_truth.json`), a minimal agent harness (one real-model call per task: pick a generated tool
and arguments, no multi-step ReAct loop - a measurement instrument, not a product feature, per this
primer's own scope note), and run the 3-arm ablation (schema-only / +map descriptions / +rule
constraints) plus the `sqlglot` lint-pass-rate check. Budgeted small and real under the existing $5
`EVAL_BUDGET_USD` cap, pre-flight estimate printed and `--confirm`-gated like WS3/WS6. The
tau-bench-style repeated-trial (`pass^k`) reliability read is lower priority than the core 3-arm
result - include it only if the budget and task suite size comfortably allow it, skip rather than
shortcut it if not, and say so plainly in the handoff.
