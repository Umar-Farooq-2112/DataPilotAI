---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS7 - verified citation for Spider 2.0, real-world enterprise text-to-SQL workflows.
---
# "Spider 2.0: Evaluating Language Models on Real-World Enterprise Text-to-SQL Workflows"

**Citation:** ICLR 2025 (Oral). arXiv:2411.07763.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2411.07763), the ICLR 2025 oral listing
(iclr.cc/virtual/2025/oral/31826), and the official project site (spider2-sql.github.io).

**Method summary:** 632 real enterprise text-to-SQL tasks against real production-scale databases
(1,000+ columns, BigQuery/Snowflake), each requiring navigating metadata, dialect documentation and
sometimes project-level code - not just a schema and a question.

**What it claims/shows:** Even strong models/agents collapse on this harder, more realistic setting
- 21.3% success with an agent framework on the best model tested, vs. 91.2% on the original Spider
and 73.0% on BIRD for the same setup - proving schema-only, isolated-query benchmarks substantially
overstate real-world readiness.

**Applies to Datapilot because:** WS7's tool-generation ablation already plans to test
schema-only vs. map-enriched vs. rule-constrained tool quality on the Store DB - Spider 2.0 is
direct evidence that the gap between "benchmark accuracy" and "real enterprise task success" is
large, a caution against over-trusting WS7's own Store-DB ablation numbers as generalizing to every
real customer database without further validation.
