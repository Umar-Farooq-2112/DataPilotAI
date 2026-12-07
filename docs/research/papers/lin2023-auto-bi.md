---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS2 - verified citation and applicability of Auto-BI's global schema-graph approach.
---
# Lin, He, Chaudhuri - "Auto-BI: Automatically Build BI-Models Leveraging Local Join Prediction and Global Schema Graph"

**Citation:** Yiming Lin, Yeye He, Surajit Chaudhuri. "Auto-BI: Automatically Build BI-Models
Leveraging Local Join Prediction and Global Schema Graph." Proceedings of the VLDB Endowment
16(10), 2023. arXiv:2306.12515.

**Verification:** `VERIFIED`. Confirmed via arXiv (arxiv.org/abs/2306.12515), the VLDB 2023
proceedings PDF (vldb.org/pvldb/vol16/p2578-he.pdf), and dblp
(dblp.dagstuhl.de/rec/journals/pvldb/LinHC23.html). Consistent author list, venue and volume/page.

**Method summary:** Two layers - (1) a local, learned join-predictor scores how likely any pair
of columns across tables is a real join key, same spirit as Rostin 2009's classifier; (2) a
global optimization step, k-Min-Cost-Arborescence (k-MCA), that treats the *whole schema* as a
graph problem: BI/star/snowflake schemas correspond to arborescences (each table has at most one
parent, the join graph is tree-shaped), so the global step picks the single most probable
tree-consistent set of joins rather than scoring each pair independently.

**What it claims:** Pairwise scoring alone (every candidate pair judged in isolation, as in
Rostin 2009 and the current Datapilot rule) cannot fix errors that only become visible globally -
e.g. two surrogate-key columns that each pairwise-score well but together would make a table have
two parents, or would make the join graph contain a cycle. A global consistency step catches
these.

**What its evaluation shows:** >0.9 F1 on a 100K+ real BI-model dataset plus 4 TPC benchmarks -
real-scale, not toy data; ablations in the paper (not independently re-verified here) are reported
to show the global k-MCA step improves over local-only scoring.

**Limits:** Built for BI/star-schema modeling specifically (assumes a roughly tree-shaped target
structure) - OLTP schemas like Pagila are not snowflake schemas, so the arborescence assumption
may not transfer directly; this is exactly the "does a global step help on our actual target
schemas, or only on BI-shaped ones" question WS2's eval must answer empirically, not assume.

**Applies to Datapilot because:** it is the direct reference for WS2 candidate (c) - a global
consistency step in the spirit of Auto-BI, to catch the "surrogate-id collision" false-positive
failure mode the plan explicitly names as a question to test (do coincidentally-overlapping
integer ID columns in 1..N produce false FK relationships under the current pairwise rule?).
