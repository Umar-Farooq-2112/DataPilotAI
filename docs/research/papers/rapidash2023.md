---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - verified citation for Rapidash, fast DC verification and discovery at scale.
---
# "Rapidash: Efficient Constraint Discovery via Rapid Verification"

**Citation:** arXiv:2309.12436, 2023. Published at VLDB 2024 as "Rapidash: Efficient Detection of
Constraint Violations" (mail.vldb.org/pvldb/volumes/17/paper/...).

**Verification:** `VERIFIED` via arXiv (arxiv.org/pdf/2309.12436) and the VLDB 2024 paper listing
(mail.vldb.org/pvldb/volumes/17/paper/Rapidash%3A%20Efficient%20Detection%20of%20Constraint%20Violations).

**Method summary:** Reframes DC verification as an orthogonal range-search problem, giving
near-linear time verification (vs. prior quadratic-in-rows algorithms) and an "anytime" discovery
algorithm that yields valid DCs incrementally rather than only after a full, expensive evidence-set
build.

**What it claims/shows:** An order-of-magnitude verification speedup over prior state of the art on
production-scale datasets, and - unlike prior discovery methods - useful partial results if
discovery is stopped early.

**Applies to Datapilot because:** Datapilot's miners already run against a `BoundedQueryBuilder`
with sampling/row caps (bounded cost per check), so Rapidash's core motivation (full evidence-set
construction is too expensive to run unbounded) matches the project's own existing constraint -
useful precedent if a future WS4 upgrade needs denial-constraint-style multi-column rules beyond
today's six miners' scope, rather than evidence that the current miners are under-scaled today.
