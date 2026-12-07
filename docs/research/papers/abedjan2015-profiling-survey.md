---
status: approved
owner: research
last_reviewed: 2026-12-07
purpose: Paper note for WS0 - verified citation and applicability of the data-profiling survey.
---
# Abedjan, Golab, Naumann - "Profiling Relational Data: A Survey"

**Citation:** Ziawasch Abedjan, Lukasz Golab, Felix Naumann. "Profiling Relational Data: A
Survey." *The VLDB Journal* 24(4), pp. 557-581, 2015. DOI: 10.1007/s00778-015-0389-y.

**Verification:** `VERIFIED`. Confirmed via web search against the DOI resolver
(doi.org/10.1007/S00778-015-0389-Y), HPI's publication page
(hpi.de/naumann/survey-on-data-profiling-published-in-vldb-journal.html, PDF mirror at
hpi.de/.../dataprofiling_main.pdf) and dblp
(dblp.dagstuhl.de/rec/journals/vldb/AbedjanGN15.html). Volume/issue/page numbers consistent
across sources.

**Method summary:** A classification survey, not a new algorithm. Organizes data-profiling
tasks into single-column (cardinalities, value distributions, patterns), multi-column within a
table (unique column combinations, functional dependencies), and multi-table (inclusion
dependencies, foreign keys) categories, and reviews algorithms and tools for each.

**What it claims:** Profiling tasks fall on a spectrum from cheap, exact, single-column
statistics to expensive, combinatorial, multi-column dependency discovery; most practical
systems approximate the latter because exhaustive search is exponential in the number of
columns.

**What its evaluation shows:** It is a survey, not an experiment - no new benchmark numbers;
it synthesizes complexity results and tool comparisons from the papers it covers.

**Limits:** Published 2015; does not cover LLM-based profiling or recent sampling-theory
results (that is Haas 1995 / Charikar 2000 / Flajolet 2007, which WS1 covers, not WS0).

**Applies to Datapilot because:** `core/analyzer/profiling.py` and `core/analyzer/relationships.py`
implement exactly the single-column (null rate, distinct count, min/max) and multi-table
(FK/inclusion-dependency) categories this survey organizes - it is the taxonomy WS0's eval
runner and WS1/WS2's later work are measured against (which category of claim is being scored:
single-column stat vs. multi-table dependency), not a technique WS0 itself implements.
