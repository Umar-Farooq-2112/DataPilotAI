---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS2 - verified citation and applicability of BINDER's n-ary inclusion-dependency discovery.
---
# Papenbrock, Kruse, Quiane-Ruiz, Naumann - "Divide & Conquer-based Inclusion Dependency Discovery" (BINDER)

**Citation:** Thorsten Papenbrock, Sebastian Kruse, Jorge-Arnulfo Quiane-Ruiz, Felix Naumann.
"Divide & Conquer-based Inclusion Dependency Discovery." Proceedings of the VLDB Endowment, 41st
International Conference on Very Large Data Bases, Kohala Coast, Hawaii, 2015.

**Verification:** `VERIFIED`. Confirmed via the HPI publication PDF
(hpi.de/.../2015_papenbrock_divide.pdf), Crossref (doi 10.1145/3357384.3357916 record), and the
HPI Metanome IND-algorithms project page listing BINDER alongside SPIDER. Author list and venue
consistent across sources.

**Note on the plan's labeling:** `RESEARCH_PLAN.md` cites this exact paper as "BINDER (Papenbrock
et al., VLDB 2015)" under WS2's reading list - search confirms the paper exists and is by these
authors at VLDB 2015, under the title above (the plan's short name "BINDER" is the system's own
name, not the paper's title).

**Method summary:** A divide-and-conquer IND-discovery system that generalizes SPIDER's
sort-and-merge approach to both unary and n-ary (composite) inclusion dependencies, and removes
SPIDER's scalability ceiling (SPIDER needs to hold sorted column data per comparison in memory;
BINDER partitions the problem so it isn't bounded that way).

**What it claims:** A single system can efficiently find both single-column and composite
inclusion dependencies, superseding the need for separate unary (SPIDER) and n-ary (e.g. earlier
MIND-family) tools.

**What its evaluation shows:** Reported up to 26x faster than SPIDER on unary INDs and over 2500x
faster than MIND on n-ary INDs, on real-scale schemas - a large, specific, checkable performance
claim (not independently re-run here, flagged as the paper's own reported number).

**Limits:** Like all exact-IND discovery, it finds candidates that *could* be foreign keys
(satisfy the inclusion property); distinguishing real FKs from coincidental inclusion still needs
a scoring/classification step on top (Rostin 2009, Zhang 2010), which BINDER does not itself do.

**Applies to Datapilot because:** it is the concrete reference for "exhaustive, composite-aware
IND discovery" as the alternative to the current pre-filtered (name-pattern-first) approach in
`core/analyzer/relationships.py` - directly relevant to whether WS2 should widen the candidate
search before scoring, not just change the scoring formula.
