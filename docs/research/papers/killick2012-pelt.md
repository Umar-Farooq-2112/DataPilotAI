---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS5 - verified citation for PELT changepoint detection.
---
# Killick, Fearnhead, Eckley - "Optimal Detection of Changepoints with a Linear Computational Cost"

**Citation:** Rebecca Killick, Paul Fearnhead, Idris A. Eckley. Journal of the American Statistical
Association, 107(500): 1590-1598, 2012.

**Verification:** `VERIFIED` via the Lancaster University eprints record
(eprints.lancs.ac.uk/id/eprint/60321) and the author's own supplementary-materials PDF
(lancaster.ac.uk/~killick/Pub/KillickFearnheadEckley2012SuppMat.pdf).

**Method summary:** PELT (Pruned Exact Linear Time) finds the optimal number and location of
changepoints in a series by minimizing a cost function, pruning candidate changepoint locations
that can be proven never optimal, achieving linear (not quadratic) computational cost under mild
conditions - exact, not approximate, unlike many faster heuristic changepoint methods.

**What it claims/shows:** Exact optimal changepoint detection is achievable at linear cost, making
it practical to apply to large series where the naive exact algorithm (quadratic cost) would be too
slow - implemented in the widely-used R `changepoint` package.

**Applies to Datapilot because:** `core/analyzer/trends.py` computes period-over-period growth
directly rather than detecting changepoints - this citation exists for the same reason as STL
above: to record PELT as the considered alternative for a "has this metric meaningfully shifted,
not just grown/shrunk smoothly" question, consistent with WS5's own documented decision to stay
minimal and deterministic rather than add this as a research contribution.
