---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS2 - verified citation and applicability of the multi-column FK discovery paper.
---
# Zhang, Hadjieleftheriou, Ooi, Procopiuc, Srivastava - "On Multi-Column Foreign Key Discovery"

**Citation:** Meihui Zhang, Marios Hadjieleftheriou, Beng Chin Ooi, Cecilia M. Procopiuc, Divesh
Srivastava. "On Multi-Column Foreign Key Discovery." Proceedings of the VLDB Endowment 3(1),
pp. 805-814, 2010.

**Verification:** `VERIFIED`. Confirmed via the VLDB proceedings page
(vldb.org/pvldb/volumes/3/paper/On Multi-Column Foreign Key Discovery), the NUS mirror
(comp.nus.edu.sg/~vldb2010/proceedings/files/papers/R72.pdf), and dblp
(dblp.dagstuhl.de/rec/journals/pvldb/ZhangHOPS10.html). Consistent author list and venue.

**Method summary:** Introduces a "randomness" scoring rule that unifies prior single-column
heuristics into one principled measure, extended to composite (multi-column) candidate keys;
proposes two approximate two-pass algorithms to evaluate it efficiently without an exhaustive
scan of every column-tuple combination.

**What it claims:** Composite FKs (e.g. `(order_id, line_no)` referencing a composite parent key)
are common in real schemas and essentially unaddressed by prior single-column-only FK-discovery
work; a principled scoring rule generalizes naturally to this case without separate heuristics
per arity.

**What its evaluation shows:** Validated on real and synthetic schemas, showing the method
recovers composite FKs that single-column methods structurally cannot represent at all.

**Limits:** Composite-key search space grows combinatorially with column count; the paper's
approximate algorithms trade some completeness for tractability - stated explicitly, not hidden.

**Applies to Datapilot because:** `core/analyzer/relationships.py`'s current inference is
single-column only, per the audit - so any schema with a composite FK produces zero candidate
relationships for it today, a silent miss rather than a low-confidence one. This paper is the
direct reference for whether that gap is worth closing in WS2's scope, or correctly deferred (the
current product's connected databases may rarely use composite FKs - that's an empirical question
for the eval, not an assumption).
