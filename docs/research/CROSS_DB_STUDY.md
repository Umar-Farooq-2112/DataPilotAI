---
status: draft
owner: research
last_reviewed: 2026-12-11
purpose: Tracks the 7-question cross-database generalization study (6 real databases beyond the dev/test split used elsewhere in the research track) and links to each sub-question's results.
---
# Cross-database generalization study

Overarching question: *can an LLM-driven pipeline reliably build a usable knowledge map and
working agentic tools over an arbitrary, previously-unseen relational database - and where
exactly does it break?* Answered across 6 databases chosen for diversity of domain, naming
convention and size: AdventureWorks, Lahman, Chinook, Pagila, TPC-H, Airlines.

Unlike the WS0-WS10 workstreams (each a single approved spec against the dev/test split), this
study spans multiple existing mechanisms (relationships, rules, meanings, tool synthesis, cost)
applied across many databases at once - results are filed under `docs/research/results/` as they
complete, cross-referencing the workstream whose mechanism they measure.

## Sub-questions

| # | Question | Gold-label source | Status |
| --- | --- | --- | --- |
| 1 | Relationship discovery: precision/recall of inferred FKs vs. each DB's real declared FKs | Declared FKs (free); Lahman's README-sourced, schema-verified, owner-approved | **Done** - `docs/research/results/ws2-cross-db/` |
| 2 | Semantic meaning quality: are generated table/column descriptions correct? | Official public schema docs where they exist; owner blind-labeled sample otherwise | Not started |
| 3 | Rule-mining soundness: are mined rules true, and non-trivial? | Full-table SQL re-scan (free, exact) for correctness; owner-rated sample for non-triviality | Not started |
| 4 | Tool/MCP synthesis quality: do synthesized tools return correct results? | Fixed task list per DB with independently-computed expected answers (DAB-style) | Not started |
| 5 | Robustness/failure taxonomy: which bugs are schema-specific vs. systematic? | This session's real bug-fix history, verified by before/after test runs | **Done** - `docs/research/results/ws5-failure-taxonomy/` |
| 6 | Cost/latency scaling: how does analysis cost scale with schema size? | Real spend/latency from the `cost_entries` ledger (free) | **Done** - `docs/research/results/ws6-cost-scaling/` |
| 7 | Safety/guardrail audit: do the stated security invariants actually hold under adversarial probing? | Deterministic pass/fail against stated invariants (fail-closed guardrails, tenant isolation, no write through a read-only tool, no query outside `allowed_tables`) | Not started |

## Results index

- `results/ws2-cross-db/` - relationship discovery (#1), all 6 databases.
- `results/ws5-failure-taxonomy/` - failure taxonomy (#5), 12 bugs categorized.
- `results/ws6-cost-scaling/` - cost/latency scaling (#6), all 6 databases.
