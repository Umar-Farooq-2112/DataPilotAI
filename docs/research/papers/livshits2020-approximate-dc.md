---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - verified citation for a formal, pluggable definition of approximate DCs.
---
# Livshits, Heidari, Ilyas, Kimelfeld - "Approximate Denial Constraints"

**Citation:** Ester Livshits, Alireza Heidari, Ihab F. Ilyas, Benny Kimelfeld. PVLDB, 2020.
arXiv:2005.08540.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2005.08540), the official code repo
(github.com/ah89/ApproxDC), and the VLDB paper listing (mail.vldb.org/pvldb/volumes/13/paper/...).

**Method summary:** Rather than picking one definition of "approximate DC," the paper defines a
general family of approximation functions satisfying a small set of natural axioms (monotonicity,
etc.), under which several existing ad-hoc definitions (e.g. "fraction of violating tuples") are
special cases. The ADCMiner algorithm mines approximate DCs for *any* function in that family, not
just one hard-coded metric.

**What it claims/shows:** The choice of approximation metric is itself a design decision with
real consequences (different metrics surface different rules from the same data), and a
discovery algorithm should be parameterized over it rather than baked to one choice.

**Applies to Datapilot because:** WS4's own question "which ranking signal (support, succinctness,
coverage, violation rate) best orders rules" is exactly the question this paper poses one level up
(which approximation metric is "right"?) - it's the strongest available justification for treating
the current single violation-rate threshold (`MAX_VIOLATION_RATE`) as one choice among several
worth comparing, not an unquestioned constant.
