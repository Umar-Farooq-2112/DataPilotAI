---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS3 - verified citation for the Spider text-to-SQL/schema-linking benchmark.
---
# Yu et al. - "Spider: A Large-Scale Human-Labeled Dataset for Complex and Cross-Domain Semantic Parsing and Text-to-SQL Task"

**Citation:** Tao Yu et al. EMNLP 2018 (aclanthology.org/D18-1425).

**Verification:** `VERIFIED` via ACL Anthology (aclanthology.org/D18-1425), arXiv
(arxiv.org/abs/1809.08887), and the official GitHub (github.com/taoyds/spider).

**Method summary:** 10,181 questions, 5,693 unique SQL queries across 200 databases, 138 domains;
critically, different databases appear in train vs. test (cross-domain split), forcing models to
generalize to unseen schemas rather than memorize one database's quirks.

**What it claims/shows:** Cross-domain generalization is hard - the best contemporary model
achieved only 12.4% exact-match accuracy on the database-split test set, far below in-domain
performance on earlier, single-database benchmarks.

**Applies to Datapilot because:** its train/test-by-database split is the same principle
`RESEARCH_PLAN.md` section 3 already mandates ("split by database, not by rows") - an independent
precedent for that methodology choice, and the schema-linking task itself (mapping a question's
terms to the right table/column) is exactly what better table/column meanings (WS3's subject) are
meant to help with downstream.
