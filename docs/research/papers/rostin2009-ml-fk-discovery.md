---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS2 - verified citation and applicability of the ML-based FK discovery paper.
---
# Rostin, Albrecht, Bauckmann, Naumann, Leser - "A Machine Learning Approach to Foreign Key Discovery"

**Citation:** Alexandra Rostin, Oliver Albrecht, Jana Bauckmann, Felix Naumann, Ulf Leser. "A
Machine Learning Approach to Foreign Key Discovery." 12th International Workshop on the Web and
Databases (WebDB), Providence, RI, 2009.

**Verification:** `VERIFIED`. Confirmed via the HPI publication PDF
(hpi.de/.../2009/WebDB09_crc.pdf), researchr.org's record, and the VLDB WebDB 2009 proceedings
index (vldb.org/dblp/db/conf/webdb/webdb2009.html). Author list and venue consistent across
sources.

**Method summary:** Two stages - (1) compute every inclusion dependency (IND) in the schema
(every column pair where one column's values are a subset of another's); (2) classify each IND as
a true foreign key or not, using a binary classifier (not sampling/threshold heuristics) trained
on features computable with standard SQL: value-overlap ratio, name similarity, data-type match,
cardinality ratio of distinct values, and whether the including/included sides look like a
primary key.

**What it claims:** Foreign-key discovery is better framed as supervised classification over IND
candidates than as a single hand-tuned threshold rule - the features above, combined, discriminate
real FKs from coincidental containment (e.g. two surrogate `id` columns that happen to overlap)
better than any one feature alone.

**What its evaluation shows:** Tested against real schemas with known FKs; the paper reports the
classifier recovering most true FKs while rejecting spurious IND candidates that simpler
containment-only rules would keep.

**Limits:** 2009-era classifiers (not deep learning); multi-column (composite) FKs are explicitly
out of scope here - that gap is exactly what Zhang et al. 2010 addresses next.

**Applies to Datapilot because:** `core/analyzer/relationships.py`'s current rule (name pattern +
type compatibility, verified by overlap >= 0.99 + parent-unique + child >= 100 rows, confidence =
overlap * min(1, support/1000)) is a single hand-tuned formula over a subset of the features this
paper's classifier would use - it never combines name similarity with overlap with cardinality in
a learned way. This is the direct precedent for WS2 candidate (b): richer pairwise features with a
small learned/tuned combiner, as an alternative to the current single formula.
