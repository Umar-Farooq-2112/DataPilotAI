---
status: draft
owner: research
last_reviewed: 2026-12-07
purpose: Plain-language primer on WS0 (foundation) before any WS0 code is written.
---
# WS0 primer: run it, freeze it, measure it

## Why this workstream exists
Every later workstream (relationships, meanings, rules, ...) needs two things that don't
exist yet: proof that the pipeline actually runs end to end against a real database, and a
reusable way to turn "did this get better" into a number. WS0 builds both. Nothing else in
`RESEARCH_PLAN.md` can honestly report a result until WS0 is done.

## The three ideas you need

**1. Precision, recall, F1.**
When the analyzer claims something (a relationship, a rule, a column meaning), it can be
right or wrong in two different ways:
- *Precision*: of the things it claimed, how many were actually true? (Are we making things
  up?)
- *Recall*: of the things that were actually true, how many did it find? (Are we missing
  things?)
- *F1* is the harmonic mean of the two — a single number that punishes you for sacrificing
  one to inflate the other (e.g. claiming every column is a foreign key gets 100% recall but
  terrible precision).
Example: Pagila's `rental` table has a real FK to `customer`. If the analyzer proposes 10
relationships and 8 are real FKs, but Pagila has 12 real FKs total: precision = 8/10 = 0.8,
recall = 8/12 = 0.67.

**2. Bootstrap confidence intervals.**
A single F1 number from one database tells you nothing about how much you'd trust it on a
database you haven't seen. The bootstrap estimates uncertainty without assuming a bell
curve: resample your units (columns, tables, or whatever you measured) *with replacement*
many times (e.g. 2000), recompute the metric each time, and read off the 2.5th/97.5th
percentile of that distribution as your 95% interval. If you only have 12 tables, the
interval will (correctly) be wide — that's the bootstrap being honest about small samples,
not a bug.

**3. Why split by database, not by rows.**
If you tune a threshold using some of Pagila's rows and test on the rest of Pagila's rows,
you're testing "does this work on more Pagila," not "does this generalize." The schema
itself (naming conventions, FK shapes, whether IDs are UUIDs or sequential ints) is what
varies between databases, so the unit of a train/test split has to be "whole database," not
"row" or "table." Dev databases (Datapilot Store, Pagila) are for tuning; test databases
(Chinook, airlines, TPC-H) are touched once per reported variant and never used to pick a
threshold.

## What WS0 actually delivers
1. A live run of `build_analysis_workflow()` against a real seeded Postgres database,
   fixing whatever breaks (the audit's blocker #1: this was never run end to end before).
2. A git tag `baseline-v0` marking that working state.
3. A generic eval runner (`tools/kb_eval/run.py`), extending the existing pattern in
   `tests/evals/test_rule_mining.py`, that takes any Postgres DB + a ground-truth file and
   writes a JSON report to `tests/evals/reports/`.
4. A metrics module: precision/recall/F1 + bootstrap CI, usable by every later workstream.
5. A budget guard: before any eval script spends LLM money, it estimates tokens/cost and
   stops if it's over `EVAL_BUDGET_USD`.
6. The dev/test database lists wired up as actual fixtures the runner can target.

## Common misconceptions
- "A bigger F1 on one database means the technique is better." Not necessarily — check the
  confidence interval width and whether it was dev or test.
- "Sampling-based profiling can prove a column is unique." It can't — a sample can only
  disprove uniqueness (find a duplicate); proving it requires an exact query. This matters
  for WS1 later but the eval runner needs to represent that distinction from the start.
- "More rules/relationships found is always better." Only if precision holds — recall
  without precision is noise, not signal.
