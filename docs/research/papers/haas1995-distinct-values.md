---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS1 - verified citation for sampling-based distinct-value estimation.
---
# Haas, Naughton, Seshadri, Stokes - "Sampling-Based Estimation of the Number of Distinct Values of an Attribute"

**Citation:** Peter J. Haas, Jeffrey F. Naughton, S. Seshadri, Lynne Stokes. VLDB 1995, pp. 311-322.

**Verification:** `VERIFIED` via the official VLDB proceedings PDF (vldb.org/conf/1995/P311.PDF) and
the VLDB DBLP anthology (vldb.org/dblp/db/conf/vldb/HaasNSS95.html).

**Method summary:** Surveys and proposes several sampling-based estimators for the number of
distinct values in a column, including a "hybrid" estimator combining multiple prior approaches;
evaluated empirically across many real and synthetic distributions for estimation error at a given
sample fraction.

**What it claims/shows:** No single classical estimator (Goodman, jackknife, etc.) dominates across
all data distributions, but the proposed hybrid estimator has the best average precision across the
tested distributions for a given sample size.

**Applies to Datapilot because:** `core/analyzer/profiling.py`'s `distinct_count_approximate` flag
exists precisely because sampled distinct counts are a hard estimation problem, not a simple ratio
scale-up - this is the foundational empirical source for WS1's question "how wrong are sampled
distinct counts," and a candidate source for a better estimator than whatever naive scaling the
current bounded query uses today.
