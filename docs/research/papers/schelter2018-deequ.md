---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - verified citation for Deequ, declarative data-quality constraint checking at scale.
---
# Schelter et al. - "Automating Large-Scale Data Quality Verification"

**Citation:** Sebastian Schelter, Dustin Lange, Philipp Schmidt, Meltem Celikel, Felix Biessmann,
Andreas Grafberger. PVLDB 11(12): 1781-1794, 2018.

**Verification:** `VERIFIED` via the official VLDB PDF (vldb.org/pvldb/vol11/p1781-schelter.pdf)
and the DOI (doi.org/10.14778/3229863.3229867).

**Method summary:** Deequ is a declarative API for "unit tests for data" (completeness,
uniqueness, value ranges, custom constraints) compiled down to a single pass of aggregation
queries, so checking many constraints costs roughly one scan rather than one scan per constraint;
it also tracks quality-metric history over time and runs anomaly detection on that history.

**What it claims/shows:** Declarative constraint checking compiled to aggregation queries is
efficient at production scale, and tracking metrics over time (not just pass/fail once) catches
drift a one-shot check misses.

**Applies to Datapilot because:** it's the clearest industrial precedent for mined rules as "unit
tests for data" - Datapilot's `confirm/edit/reject` workflow turns a mined rule into exactly this
kind of standing check; Deequ's historical-metric-tracking idea is relevant to a future question
(not in WS4's current scope) of whether confirmed rules should be re-checked over time rather than
evaluated once at confirmation.
