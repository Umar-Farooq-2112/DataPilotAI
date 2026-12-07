---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - verified citation for denial constraints and FASTDC discovery/scoring.
---
# Chu, Ilyas, Papotti - "Discovering Denial Constraints"

**Citation:** Xu Chu, Ihab F. Ilyas, Paolo Papotti. PVLDB 6(13): 1498-1509, 2013 (VLDB 2013).

**Verification:** `VERIFIED` via the VLDB paper page (ds.eurecom.fr/publication/chuip13), the author's own
PDF (cs.uwaterloo.ca/~ilyas/papers/ChuVLDB2014.pdf), and bibtex.github.io's VLDB-2013 index.

**Method summary:** Denial constraints (DCs) are a universally-quantified predicate logic
formalism strictly more expressive than functional/conditional functional dependencies (they can
express order comparisons like `<=`, not just equality). The FASTDC algorithm discovers minimal
DCs from data using "evidence sets" (pairs of tuples and the predicates that distinguish them) and
a scoring function over support/succinctness to rank discovered constraints for user review rather
than dumping every syntactically valid one.

**What it claims/shows:** DCs subsume FDs, CFDs and order constraints in one formalism; FASTDC
finds minimal covers efficiently and its interestingness score (favoring constraints backed by more
evidence and stated more concisely) correlates with constraints a human would judge meaningful.

**Applies to Datapilot because:** `column_comparison` rules (`core/analyzer/rules/miners.py`,
`evaluate_column_comparison`) are a restricted, two-column special case of a denial constraint
(`NOT (l.col <= r.col)` is exactly a DC predicate) - this paper is the formal ancestor of that
miner and its "scoring for user review" idea is directly relevant to WS4's ranking question
(support, succinctness, coverage, violation rate - which signal orders rules best for the
confirm/edit/reject workflow).
