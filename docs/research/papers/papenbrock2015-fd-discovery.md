---
status: approved
owner: research
last_reviewed: 2026-12-07
purpose: Paper note for WS0 - verified citation and applicability of the FD-discovery evaluation, used as a model of rigorous comparison.
---
# Papenbrock et al. - "Functional Dependency Discovery: An Experimental Evaluation of Seven Algorithms"

**Citation:** Thorsten Papenbrock, Jens Ehrlich, Jannik Marten, Tommy Neubert, Jan-Peer
Rudolph, Martin Schonberg, Jakob Zwiener, Felix Naumann. "Functional Dependency Discovery: An
Experimental Evaluation of Seven Algorithms." *Proceedings of the VLDB Endowment* 8(10), pp.
1082-1093, 2015. DOI: 10.14778/2794367.2794377.

**Verification:** `VERIFIED`. Confirmed via the DOI/Crossref record
(api.crossref.org/works/10.14778%2F2794367.2794377), HPI's publication PDF
(hpi.de/.../2015_papenbrock_functional.pdf), and dblp
(dblp.dagstuhl.de/rec/journals/pvldb/PapenbrockEMNRZ15.html). Volume/issue/page numbers and
author list consistent across sources.

**Method summary:** Re-implements seven published FD-discovery algorithms under one common
framework (not re-using each paper's own, incomparable benchmark code) and runs all seven
against the same synthetic and real-world datasets, varying data characteristics (column
count, row count, duplicate rate) systematically.

**What it claims:** Published algorithms are usually only validated against the dataset shapes
their own authors chose; a fair comparison requires one shared harness and one shared set of
datasets run across all candidates, including the ones not "home team."

**What its evaluation shows:** All seven algorithms' runtime is highly sensitive to specific
data characteristics (column count dominates some, duplicate rate dominates others); no single
algorithm wins across all tested shapes - re-implementing a competitor fairly, instead of
quoting its published numbers, changed the ranking in several cases.

**Limits:** FD discovery specifically, not schema profiling or meaning inference in general;
used here as a methodology model, not as source of a technique WS0 implements.

**Applies to Datapilot because:** it is the template for *how* WS0's eval runner must be built
- one shared harness (`tools/kb_eval/run.py`), one shared metrics module, applied identically
across every workstream's "keep current" vs. candidate variants, rather than each workstream
inventing its own ad hoc comparison script. This is the direct justification for building a
*generic* runner in WS0 instead of a one-off script per workstream.
