---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS6 - verified citation for BARGAIN, cost reduction with statistical accuracy guarantees for LLM data processing.
---
# Zeighami, Shankar, Parameswaran - "BARGAIN: Cut Costs, Not Accuracy - LLM-Powered Data Processing with Guarantees"

**Citation:** Sepanta Zeighami, Shreya Shankar, Aditya Parameswaran (UC Berkeley EPIC Data Lab),
2025. ACM, doi.org/10.1145/3769776.

**Verification:** `VERIFIED` via the official ACM Digital Library record
(dl.acm.org/doi/abs/10.1145/3769776) and the author's own site (szeighami.github.io), both naming
the same paper independently; `RESEARCH_PLAN.md`'s own note ("listed on the EPIC site; find the
paper") is satisfied - this is that paper.

**Method summary:** For batch LLM-powered data-processing tasks (e.g. classify every row in a
table), uses an adaptive sampling strategy plus a statistical estimation procedure to decide, per
batch, how many rows actually need the expensive model to call vs. how many can be answered by a
cheaper model or skipped, while giving a formal statistical guarantee on the resulting accuracy
(or precision, or recall - the guarantee target is selectable).

**What it claims/shows:** Reduces cost by up to 86% more than prior state-of-the-art approaches
across 8 real datasets, while still providing a provable guarantee on output quality, not just an
empirical average.

**Applies to Datapilot because:** this is the closest fit of any WS6 source to Datapilot's own
per-table batch shape (`core/analyzer/meanings.py`'s one-call-per-table pattern, and WS4's
per-rule LLM explanation calls) rather than a single interactive query - its sampling/guarantee
approach is a candidate design for a future "explain only the top-k rules (cost cap)" upgrade
(already in WS4's own candidate-upgrades list) that wants a statistical bound on coverage, not just
an arbitrary k.
