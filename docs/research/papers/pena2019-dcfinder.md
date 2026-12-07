---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - verified citation for DCFINDER, approximate + exact denial constraint discovery.
---
# Pena, de Almeida, Naumann - "Discovery of Approximate (and Exact) Denial Constraints"

**Citation:** Eduardo H. M. Pena, Eduardo C. de Almeida, Felix Naumann. PVLDB 13(3): 266-278, 2019
(VLDB 2020 presentation).

**Verification:** `VERIFIED` via the official VLDB PDF (mail.vldb.org/pvldb/volumes/13/paper/...),
HPI's own publication page (hpi.de/.../2019_pena_discovery.pdf), and the DOI
(doi.org/10.14778/3401960.3401966).

**Method summary:** DCFINDER discovers both exact and *approximate* DCs (ones violated by a small,
bounded fraction of rows rather than zero) from data, built around an evidence-set structure
specifically designed to scale the approximate case, which is combinatorially harder than the
exact one.

**What it claims/shows:** DCFINDER is the most efficient published approximate-DC discovery
algorithm at the time, and is competitive with or better than exact-DC-only tools even on the exact
case.

**Applies to Datapilot because:** every miner in `core/analyzer/rules/miners.py` already treats
"approximate" as first-class (`MAX_VIOLATION_RATE = 0.005` in `evaluate_range`,
`evaluate_column_comparison`'s `violation_rate > (1 - 0.995)` check) rather than requiring zero
violations - this paper is direct precedent that approximate rules are the right generalization
(real data has exceptions) and is the clearest source for WS4's "explicit violation-rate tolerance"
candidate upgrade.
