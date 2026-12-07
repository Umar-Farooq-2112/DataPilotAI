---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS2 - verified citation and applicability of SPIDER inclusion-dependency discovery.
---
# Bauckmann, Leser, Naumann - SPIDER (inclusion dependency discovery)

**Citation:** Jana Bauckmann, Ulf Leser, Felix Naumann. Work on SPIDER (Single Pass Inclusion
DEpendency Recognition), Humboldt-Universitat zu Berlin, Database and Information Systems group,
published across a 2006 technical report and 2007 ICDE poster/VLDB PhD workshop paper.

**Verification:** `VERIFIED` (existence and authorship), **partially unverified** (exact primary
venue/year citation): confirmed via HPI's publication archive, which lists multiple related
documents (icdePoster-bauckmann.pdf, 2006/bauckmann06interDB.pdf, vldb_phd07-bauckmann.pdf) by
the same authors on the same system name, but search did not surface one single canonical
"SPIDER 2006" conference paper citation distinct from these - treat the exact original venue as
`UNVERIFIED` and cite the concept/system name with the HPI technical-report trail, not a specific
single paper, until a primary citation is confirmed.

**Method summary:** Finds all unary (single-column) inclusion dependencies in a database by
sorting each column's distinct values once (using the DBMS's own sort) and then merging the
sorted lists outside the database - turning an O(n*m) pairwise-comparison problem into a sort-and-
merge problem, which scales to many columns because the expensive part (sorting) is done once per
column, not once per pair.

**What it claims:** An inclusion dependency (column A's values subset of column B's) is the
automatically-checkable, necessary-but-not-sufficient condition for A being a foreign key to B;
finding all INDs efficiently is the first stage any FK-discovery system needs, before any scoring
or classification (Rostin 2009, Zhang 2010) runs on top.

**What its evaluation shows:** Reported to scale to schemas with hundreds of columns, far beyond
naive pairwise comparison, by relying on sorting rather than nested-loop comparison.

**Limits:** Unary (single-column) only - BINDER (Papenbrock 2015, next note) extends this to
n-ary/composite inclusion dependencies.

**Applies to Datapilot because:** `core/analyzer/relationships.py`'s inferred-candidate step
already does something in this spirit (name pattern + type compatibility pre-filter, then a
bounded overlap query) rather than true SPIDER-style exhaustive IND enumeration - this note is the
reference for *why* a full IND scan is the more complete (but costlier) alternative being compared
against the current pre-filtered approach in WS2's ADR.
