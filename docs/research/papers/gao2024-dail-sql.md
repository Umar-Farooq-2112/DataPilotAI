---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS7 - verified citation for DAIL-SQL and why constrained templates beat free-form SQL for safety.
---
# Gao et al. - "Text-to-SQL Empowered by Large Language Models: A Benchmark Evaluation" (DAIL-SQL)

**Citation:** Dawei Gao, Haibin Wang, Yaliang Li, Xiuyu Sun, Yichen Qian, Bolin Ding, Jingren Zhou.
PVLDB 17(5): 1132-1145, 2024 (VLDB 2024).

**Verification:** `VERIFIED` via the official VLDB PDF (vldb.org/pvldb/vol17/p1132-gao.pdf), arXiv
(arxiv.org/abs/2308.15363), and the official code repo (github.com/beachwang/dail-sql).

**Method summary:** A systematic benchmark of prompt-engineering strategies for LLM-based
text-to-SQL (which in-context examples to pick, how to encode schema structure, token efficiency
tradeoffs), yielding DAIL-SQL, which reached 86.6% execution accuracy on Spider at the time -
state of the art by free-form SQL generation.

**What it claims/shows:** Free-form SQL generation can reach very high accuracy with the right
prompt engineering, but accuracy is not safety: a correct-on-average generated query is still a
query the system must trust to execute, with no structural limit on what it can read or write.

**Applies to Datapilot because:** it's the strongest "free-form SQL generation works well" result
to weigh against WS7's own templated-tool design (`entity_list`, `entity_lookup`, etc. in
`core/builder/templates/`, parameterized `:name` SQL only) - the comparison this paper sets up for
WS7 is precisely "why constrained templates over free-form SQL" (per `RESEARCH_PLAN.md`'s WS7
entry): DAIL-SQL shows free-form generation *can* be made accurate, so the safety argument for
templates has to stand on its own (bounded blast radius, no injection surface, no accidental writes)
rather than on free-form SQL being unreliable.
