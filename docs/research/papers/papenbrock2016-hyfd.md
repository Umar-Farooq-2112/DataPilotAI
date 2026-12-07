---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - verified citation for HyFD, hybrid (sample + validate) FD discovery.
---
# Papenbrock, Naumann - "A Hybrid Approach to Functional Dependency Discovery"

**Citation:** Thorsten Papenbrock, Felix Naumann. SIGMOD 2016.

**Verification:** `VERIFIED` via HPI's own publication PDF (hpi.de/.../2016_papenbrock_a.pdf) and
HPI's announcement page ("two papers on data profiling accepted at SIGMOD 2016").

**Method summary:** Combines a fast row-based sampling phase (finds likely FD candidates from a
small, non-random sample) with a column-based validation phase (confirms/refutes each candidate
against the full data), rather than committing to one family of techniques; the same authors as
Papenbrock 2015's FD-discovery survey already cited for WS0.

**What it claims/shows:** Outperforms both pure row-based and pure column-based prior approaches,
and scales to markedly larger datasets than either, by only paying the expensive validation cost
on candidates the cheap sampling phase already found plausible.

**Applies to Datapilot because:** it's the same sample-first-then-validate shape every miner in
`core/analyzer/rules/miners.py` already uses (a cheap `candidates_*` function using only profile
stats, then an expensive `build_*_query`/`evaluate_*` step against live data) - direct precedent
that this two-phase design is the right one for discovery-at-scale, not just a cost-saving
shortcut specific to Datapilot's gateway constraints.
