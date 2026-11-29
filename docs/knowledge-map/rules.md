---
status: implemented
owner: core/analyzer
last_reviewed: 2026-11-30
purpose: Exact schemas and semantics of every mined rule type (SPEC-008 R7).
---
# Rule schemas

Every rule is a structured `knowledge_items` row of kind `rule`: `body = {type, table, columns,
params, soft}`, `evidence = {support, violations, violation_rate, sample_violations (<= 5,
masked), checked_at, approximate}`, `confidence = (1 - violation_rate) * min(1, support / 1000)`.
`params` is validated against exactly one Pydantic model per `type`
(`core/analyzer/rules/models.py`); an invalid `params` object is rejected (`422`, R10 AC9).

| `type` | `params` (exact) | Meaning |
| --- | --- | --- |
| `allowed_values` | `{values: [...]}` | the column only ever holds one of `values` |
| `range` | `{min?, max?, min_exclusive?: bool}` | numeric or ISO-date values stay within bounds |
| `unique` | `{columns: [col]}` or `{columns: [col, col]}` | the column (or pair) is unique |
| `not_null` | `{when?: {column, in: [...]}}` | always present, or present whenever `column` is one of `in` |
| `status_transition` | `{history: {table, entity_column, time_column, from_column?, to_column?, status_column?}, target: {table, column}, allowed: [[from, to], ...]}` | `target.column` only moves along `allowed` edges |
| `column_comparison` | `{left: {table, column}, op: "<=" \| "<" \| ">=" \| ">" \| "==", right: {table, column}, via?: [{from: {table, column}, to: {table, column}}]}` (`via` at most 2 hops) | `left` vs `right`, possibly across a relationship |

`status_transition.history` needs either `from_column`+`to_column` (a dedicated history/audit
table) or a single `status_column` (transitions derived with `LAG` over time, SPEC-008 R7).

## Miners (`core/analyzer/rules/miners.py`)
Each miner is deterministic code: it generates candidates from the table's profile (R3) and schema
snapshot, builds a bounded check query (R2) for each candidate, and only suggests a rule that
passes its thresholds. The LLM (`small` tier) is used for exactly one thing: the rule's
one-sentence plain-English explanation, generated from the already-checked structured rule, never
used to decide what the rule is or whether it holds.

- **`allowed_values`**: columns with 2-20 distinct values, distinct share <= 2% of rows, support
  >= 100, type text/enum/int/bool, not an id or free text. **Split-half stability**: the sample is
  split into two random halves; every value with a share >= 1% must appear in both. A constant
  column (1 distinct value) is never suggested (this also covers the Datapilot Store's
  `orders.currency`/`products.currency` decoys).
- **`range`**: numeric columns get `>= 0` or `> 0` (whichever the observed minimum satisfies) when
  support >= 100 and the column's semantic type is money, quantity or percentage; a percentage-like
  column also gets `0 <= x <= 100`. Date ordering is left to `column_comparison`.
- **`unique`**: undeclared single- or two-column uniqueness where distinct count equals non-null
  count on the sample, **and** either an exact bounded `count(*)` vs `count(DISTINCT ...)` check
  (tables at or under `ANALYZER_FULL_SCAN_MAX_ROWS`) or an existing unique index as evidence
  (larger tables; suggested with `approximate: true`). Already-declared PK/unique constraints are
  skipped (R7 AC8).
- **`not_null`**: nullable columns with 0 observed nulls (support >= 100); conditional form: for a
  categorical column with <= 20 values, a value `v` such that the target is never null when the
  category is `v` (support for `v` >= 100).
- **`status_transition`**: needs a history source (R7's two shapes above); allowed transitions are
  those whose count >= `max(5, 0.1% of all transitions)`.
- **`column_comparison`**: same-table date/numeric pairs with compatible semantic types and related
  names (`paid_at`/`shipped_at`, `amount`/`total`), plus one-hop pairs across an R6 relationship
  comparing money-like columns. Suggested when the comparison holds on >= 99.5% of non-null pairs
  (support >= 100); 0 violations -> `soft: false`, any violations -> `soft: true` with the
  violation evidence (this is how the Datapilot Store's rule 5, `payments.amount` vs the order
  total, is reported: soft, with its 12 known mismatches, never as a hard rule).

## Confidence and thresholds
A rule needs both enough support (default >= 100 rows) and a low violation rate to be suggested at
all; `confidence_from_evidence` in `core/analyzer/rules/models.py` computes the final score from
the two. See `docs/knowledge-map/analysis.md` for how a `confirmed` rule becomes a guardrail
(SPEC-009) and `docs/testing/datapilot-store.md` for the ground-truth numbers these miners are
scored against.
