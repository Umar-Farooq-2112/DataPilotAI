---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - verified citation for TANE, the foundational FD/approximate-FD discovery algorithm.
---
# Huhtala, Karkkainen, Porkka, Toivonen - "TANE: An Efficient Algorithm for Discovering Functional and Approximate Dependencies"

**Citation:** The Computer Journal, 42(2): 100-111, 1999.

**Verification:** `VERIFIED` via the official algorithm page (cs.helsinki.fi/research/fdk/datamining/tane)
and HPI's own course materials citing it (hpi.de/.../DP_06_FDs.pdf), both independent of each other.

**Method summary:** Partitions rows by attribute-value equivalence classes (rather than
pairwise tuple comparison) to test functional-dependency validity efficiently, level-wise over
increasing attribute-set size; the same partition structure cheaply yields *approximate* FDs
(tolerating a bounded count of exception rows) and identifies which specific rows violate them.

**What it claims/shows:** Several orders of magnitude faster than prior tuple-comparison-based FD
discovery on benchmark data, and scales to much larger relations.

**Applies to Datapilot because:** it's the foundational algorithm the field's later FD/DC discovery
work (HyFD, FASTDC, DCFINDER, Rapidash) builds on - cited here so WS4's "learn: keys, functional
dependencies" track has its origin point, and its partition-based approximate-FD idea is the same
shape as `evaluate_unique`'s `violations = max(0, total - distinct)` tolerance-of-zero check today
(a stricter, unconditional special case of what TANE generalizes).
