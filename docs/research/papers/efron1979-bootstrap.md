---
status: approved
owner: research
last_reviewed: 2026-12-07
purpose: Paper note for WS0 - verified citation and applicability of the bootstrap method used for confidence intervals.
---
# Efron - "Bootstrap Methods: Another Look at the Jackknife"

**Citation:** B. Efron. "Bootstrap Methods: Another Look at the Jackknife." *The Annals of
Statistics* 7(1), pp. 1-26, 1979.

**Verification:** `VERIFIED`. Confirmed via Project Euclid
(projecteuclid.org/euclid.aos/1176344552), a university course-reading mirror
(sites.stat.washington.edu/courses/stat527/s13/readings/ann_stat1979.pdf), and a second
mirror (russell-davidson.research.mcgill.ca/e662/Efron79.pdf). Volume/issue/page numbers
consistent across sources.

**Method summary:** Introduces the bootstrap: resample the observed data with replacement to
build an empirical distribution of a statistic, then use that distribution's spread to
estimate the statistic's standard error or confidence interval, without assuming a parametric
(e.g. normal) sampling distribution. Shows the jackknife is a linear approximation to the
bootstrap.

**What it claims:** The method works "satisfactorily" across a range of estimation problems,
including ones where no closed-form variance formula exists - which is exactly the case for
precision/recall/F1 computed over a handful of tables or rules.

**What its evaluation shows:** Worked examples (not a modern benchmark suite, given the
paper's age) comparing bootstrap and jackknife variance estimates against known values on
textbook problems; the bootstrap matches or beats the jackknife.

**Limits:** The original paper does not address resampling *units* for structured/grouped data
(e.g. resampling whole tables vs. whole rows) - that choice (resample the comparison unit:
table, column, relationship, or rule, matching the plan's "split by database, not rows"
principle) is WS0's own design decision, documented in ADR-013, not something this paper
prescribes.

**Applies to Datapilot because:** `tools/kb_eval/metrics.py`'s `bootstrap_ci` is a direct,
standard implementation of this method - precision/recall/F1 computed on at most a few dozen
tables/rules per database has no tractable closed-form CI, and the bootstrap requires no
distributional assumption, which matters given how non-normal small counts of
true/false-positives are.
