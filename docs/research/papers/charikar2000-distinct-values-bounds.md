---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS1 - verified citation for the hard lower bound on sample-based distinct-value estimation error.
---
# Charikar, Chaudhuri, Motwani, Narasayya - "Towards Estimation Error Guarantees for Distinct Values"

**Citation:** Moses Charikar, Surajit Chaudhuri, Rajeev Motwani, Vivek R. Narasayya. PODS 2000,
pp. 268-279.

**Verification:** `VERIFIED` via the VLDB DBLP anthology mirror (vldb.org/dblp/db/conf/pods/CharikarCMN00.html)
and the bibtex.github.io PODS-2000 index.

**Method summary:** Proves a lower bound: any estimator examining only `r` of `n` rows must have
expected error at least on the order of `sqrt(n/r)` on some data distribution - no sampling scheme
can beat this without reading a near-complete fraction of the table. Introduces GEE (Generalized
Estimator of Equivalences), which matches this lower bound.

**What it claims/shows:** This is a negative, structural result, not a better-algorithm result: no
distinct-value estimator can guarantee low error from a small sample on adversarial/natural data,
full stop - the question is only how close to the unavoidable error a given estimator gets.

**Applies to Datapilot because:** it's the formal reason `RESEARCH_PLAN.md`'s WS1 entry says "a
sample cannot prove uniqueness or an allowed-values set, only disprove it" - `evaluate_unique` and
`evaluate_allowed_values` in `core/analyzer/rules/miners.py` already behave consistently with this
(both only ever reject a candidate from sample evidence, never confirm one purely from a sample
without the full-support check), but this paper is the citable reason that design is forced, not a
stylistic choice.
