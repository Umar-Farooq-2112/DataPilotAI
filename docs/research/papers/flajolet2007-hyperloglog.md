---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS1 - verified citation for HyperLogLog, the standard sketch-based cardinality estimator.
---
# Flajolet, Fusy, Gandouet, Meunier - "HyperLogLog: The Analysis of a Near-Optimal Cardinality Estimation Algorithm"

**Citation:** Philippe Flajolet, Eric Fusy, Olivier Gandouet, Frederic Meunier. Discrete
Mathematics & Theoretical Computer Science, 2007 (AofA conference proceedings).

**Verification:** `VERIFIED` via the official journal/proceedings page (dmtcs.episciences.org/3545)
and its DOAJ listing (doaj.org/article/24b2d87559e0433c99d8b9d2f7018587).

**Method summary:** A probabilistic sketch (derived from the 1984 Flajolet-Martin algorithm, via
LogLog) that estimates the cardinality (distinct count) of a multiset in a single pass, using a
small fixed amount of memory (on the order of kilobytes) regardless of the input size, with
typical accuracy around 2% even for cardinalities beyond 10^9.

**What it claims/shows:** Near-optimal cardinality estimation is achievable in genuinely tiny,
bounded memory with one scan - a fundamentally different approach from row-sampling estimators
(Haas 1995, Charikar 2000), trading the *sample-size-vs-accuracy* tradeoff for a *memory-vs-accuracy*
one.

**Applies to Datapilot because:** Postgres itself doesn't expose a built-in HLL sketch (that's a
contrib extension, not in the stack list), but this is the standard alternative worth naming
against `RESEARCH_PLAN.md`'s WS1 question "are there statistics Postgres already provides for free"
- if `pg_stats`'s existing `n_distinct` estimate (itself a sampling-based number, not HLL) proves
too imprecise for a given table, HLL is the textbook reference point for what a one-pass, bounded-
memory alternative looks like, not a Datapilot-specific invention.
