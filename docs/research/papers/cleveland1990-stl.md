---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS5 - verified citation for STL decomposition.
---
# Cleveland, Cleveland, McRae, Terpenning - "STL: A Seasonal-Trend Decomposition Procedure Based on Loess"

**Citation:** Robert B. Cleveland, William S. Cleveland, Jean E. McRae, Irma Terpenning. Journal of
Official Statistics, 6(1): 3-73, 1990.

**Verification:** `VERIFIED` via statsmodels' own documented implementation
(statsmodels.org/dev/examples/notebooks/generated/stl_decomposition.html) and R's built-in `stl`
function documentation (search.r-project.org/CRAN/refmans/stats/html/stl.html), both independently
citing the same 1990 paper and method.

**Method summary:** Decomposes a time series into trend, seasonal and remainder components using
iterated Loess (locally weighted regression) smoothing: smooth to estimate the trend, subtract and
smooth the remainder to extract a (slowly changing, not fixed) seasonal component, repeat a few
iterations.

**What it claims/shows:** Produces a robust decomposition that handles a seasonal component whose
shape changes slowly over time (unlike classical decomposition's fixed seasonal pattern), widely
adopted (shipped in R's base `stats` package and Python's `statsmodels`).

**Applies to Datapilot because:** `core/analyzer/trends.py`'s `compute_trends` is deliberately
deterministic, not STL-based (counts over time, top-value shares, period-over-period growth) -
`RESEARCH_PLAN.md`'s own WS5 entry already decides "keep it minimal and deterministic... not a
research contribution," so this citation exists to record that STL was the considered, more
sophisticated alternative, not an oversight - useful precedent if a future need (seasonality-aware
trend detection) ever reopens this decision.
