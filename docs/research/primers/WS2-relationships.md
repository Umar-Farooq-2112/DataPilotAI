---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: Plain-language primer on WS2 (relationship discovery) before any WS2 code is written.
---
# WS2 primer: relationship (foreign key) discovery

## Why this workstream exists
`core/analyzer/relationships.py` infers which columns are foreign keys using one hand-tuned
formula: name pattern + type compatibility as a pre-filter, then a bounded overlap query, scored
as `confidence = overlap * min(1, support/1000)`, accepted when overlap >= 0.99, the parent side
is unique, and the child side has >= 100 non-null rows. This is plausible but was never compared
against the literature's actual techniques, and the audit names a specific suspected failure
mode: integer surrogate keys that coincidentally overlap (two `id` columns both running 1..N will
satisfy a naive overlap check even with no real relationship between them).

## The three ideas you need

**1. Inclusion dependency vs. foreign key.**
An inclusion dependency (IND) is a purely structural fact: every value in column A also appears in
column B. A foreign key is a *semantic* claim: column A's values are supposed to reference column
B because that's what the schema means. Every real FK is an IND, but not every IND is a real FK -
two unrelated surrogate-key columns can satisfy the IND condition by coincidence. Finding INDs is
necessary but not sufficient; a FK-discovery system needs a second step that judges which INDs are
real.

**2. Pairwise scoring vs. global consistency.**
The current rule and most of the literature (Rostin 2009, Zhang 2010) score each candidate
column-pair independently: does this pair look like a FK? A newer line of work (Auto-BI, Lin
2023) adds a *global* step: once every pair has a score, treat the whole schema as a graph and
ask whether a globally consistent, tree-shaped join structure exists - this catches errors that
are invisible pair-by-pair, such as a table that would end up with two "parents" if every
high-scoring pair were accepted independently.

**3. Why coincidental containment happens.**
Surrogate integer primary keys are usually dense sequences starting near 1. If table A has 500
rows and table B has 2,000 rows, A's PK values (1..500) are trivially a subset of B's PK values
(1..2000) - a perfect IND with zero semantic meaning. The current rule's defenses against this are
name-pattern matching (requiring the column names to look related) and a support threshold
(`support/1000`); whether these are sufficient, or whether Pagila/Chinook/airlines produce actual
false positives despite them, is an empirical question WS2's eval must answer, not assume.

## What WS2 actually delivers
1. Baseline: current relationship inference's precision/recall/F1 (with bootstrap CI) on Pagila,
   Chinook, airlines and the Datapilot Store, with declared FKs hidden and then "recovered" by
   the analyzer - exactly what `tests/evals/fixtures/pagila_ground_truth.json` (built for WS0) is
   for.
2. A decision, backed by the ADR, among: (a) keep current; (b) richer pairwise features with a
   small tuned/learned combiner (Rostin 2009's approach); (c) add a global consistency step (Auto-
   BI's k-MCA, adapted); (d) LLM-adjudicated ambiguous candidates only. "Keep current" is a valid,
   defensible outcome if the eval shows no real problem.
3. A specific test for the surrogate-id-collision failure mode: does the current rule produce a
   false-positive relationship between two unrelated, coincidentally-overlapping integer columns
   on any of the eval databases?
4. Failure analysis by type: composite keys (out of scope for the *current* rule entirely, single-
   column only), surrogate-id collisions, cross-schema candidates.

## Common misconceptions
- "A high overlap score proves a real foreign key." It doesn't - it proves an inclusion
  dependency, which can be coincidental. Overlap is necessary, not sufficient.
- "More candidate relationships found is better." Only if precision holds; an overly permissive
  rule just relocates the problem from "missed relationships" to "false relationships," which is
  often worse for downstream tool generation (wrong joins).
- "A global/graph-based step is strictly better than pairwise scoring." Auto-BI's own domain is
  BI/star schemas, which are closer to tree-shaped by construction; whether that assumption holds
  for Datapilot's actual OLTP-style target schemas (Pagila, Chinook) is exactly what the eval must
  check, not something to assume transfers.
