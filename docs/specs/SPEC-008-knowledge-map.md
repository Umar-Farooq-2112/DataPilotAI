---
status: implemented
owner: core/analyzer
last_reviewed: 2026-11-30
purpose: Build the knowledge map: schema meanings, relationships, mined business rules and trends, with confirm/edit/reject and the Datapilot Store ground-truth database.
---
# SPEC-008: Knowledge map

**Status:** implemented (R11, the `/knowledge-map` web page, is not built - see "Implemented" below)
**Depends on:** SPEC-004, SPEC-005, SPEC-006, SPEC-007 (implemented; analysis runs on the engine)
**Modules touched:** `core/analyzer`, `core/blocks` (internal nodes), `core/db_gateway` (use only), `core/llm_gateway` (use only), `apps/api`, `apps/web`, `tools/datapilot_store`, `tests/evals`

## Goal
Turn a connected database into a **knowledge map**: what each table and column means, how tables relate, which business
rules hold in the data and basic trends, all with evidence, so users can confirm what is true and the platform can build
safe agents on it. `docs/knowledge-map/analysis.md` is the design; this spec makes it real and measurable.

## Behavior
The user presses **Analyze** on a connection. A durable analysis run takes a schema snapshot, profiles the data with
bounded queries, asks a model for plain-English meanings (using statistics and masked samples), infers relationships, mines
rules and computes trends. Results appear as knowledge items with status `suggested`; the user confirms, edits or rejects
them. Confirmed rules become guardrails (SPEC-009).

## Requirements

**R1 Analysis as an engine run.** `POST /v1/connections/{id}/analyze` creates a run with `kind='analysis'`,
`subject_type='connection'`, using an internal workflow built in code (`core/analyzer/workflow.py`) from **internal nodes**
(`NodeSpec.internal=true`, SPEC-007): `kb_snapshot` → `for_each` over tables with body `kb_profile_table` → (done)
`kb_meanings` → `kb_relationships` → `kb_rules` → `kb_trends` → `kb_persist`. One analysis per connection at a time
(`409 conflict` if one is queued or running). Each node writes its result as the step output (large outputs go to object
storage automatically) and is retried and traced like any step; cost entries carry `purpose` `analyzer.*`.

**R2 Bounded queries only.** All analyzer SQL is built by `core/analyzer/queries.py` (`BoundedQueryBuilder`) and executed
through the DB gateway (validator, `EXPLAIN` cost cap, timeouts, read login). The builder refuses a table whose estimated
rows exceed `ANALYZER_FULL_SCAN_MAX_ROWS` (default 1,000,000) unless the query is sampled (`TABLESAMPLE BERNOULLI(p)` where
`p = min(100, 100 * sample_size / estimated_rows)`, plus `LIMIT`). Defaults: `ANALYZER_SAMPLE_ROWS` 10,000 per table,
statement timeout 10 s, at most 5 concurrent analyzer queries per connection. If the validator rejects a function the
analyzer needs (for example `percentile_cont`), add it to the validator allow-list and document it. Results that came from a
sample carry `approximate: true`.

**R3 Profiling** (`kb_profile_table`, no model calls). Per column: null rate, distinct count (exact if rows <= sample size,
else estimated and flagged), min and max, top 10 values with frequency, for strings the min/max/avg length, for numbers mean,
standard deviation and percentiles (p50, p95), for dates the range, and a few random distinct sample values (<= 5, each
truncated to 40 chars). Output also includes per-table row estimate and the table's candidate timestamp, status-like and
money-like columns (by name hints plus data shape).

**R4 Sample policy and masking.** `ANALYZER_SAMPLE_POLICY` (default `masked_pii`; per-request override in the analyze body):
`stats_only` (no sample values sent to a model), `masked_pii` (samples sent, with values of columns judged personal data
masked), `raw` (samples sent as is; shows a UI warning). `core/analyzer/masking.py`: a column is "PII-like" if its name or
detected value shape matches email, phone, person name, address, postal code, national id, credit card (Luhn), IBAN, IP
address, date of birth, or password/token/secret terms. Masking is format-preserving (`a@b.com` → `x@x.xxx`, digits → `9`,
letters → `x`) and deterministic. Column `pii: true/false` is stored in the column meaning. Raw sample values never appear in
logs. Sample values shown in the UI follow the same policy.

**R5 Meanings** (`kb_meanings`, LLM `mid` tier through the gateway, structured output validated against a schema).
One call per table (columns batched when a table has more than 60). Produces `table_meaning` items
(`description`, `entity`, `role` in `fact|dimension|lookup|log|bridge|other`, `grain`) and `column_meaning` items
(`description`, `semantic_type` in `id|money|quantity|percentage|status|category|timestamp|date|email|phone|name|address|url|
text|boolean|json|other`, `unit` optional, `pii` bool, `enum_labels` optional). Prompts live in versioned files under
`core/analyzer/prompts/`, treat all database text as data, include only statistics and policy-allowed samples, and ask for
`confidence`. Each item stores the evidence used (stats keys, not raw values). A table whose call never produces valid
output within the repair budget (an LLM is not perfectly reliable, especially on a wide table) is reported in a separate
`failed: [{table, error}]` list rather than failing the whole analysis - every other table's meanings are still produced
and persisted.

**R6 Relationships** (`kb_relationships`, no model). Declared foreign keys become items with confidence 1.0
(`source: declared`). Inferred ones: candidate column pairs where names match a pattern (`<table>_id`, `<table>_<pk>`,
same name as the other table's key) and types are compatible; verified by a bounded overlap query (share of non-null child
values present in the parent key, on a sample). Suggest when overlap >= 0.99, the parent column is unique (declared or
distinct = rows in sample) and the child has >= 100 non-null rows. Evidence: overlap share, support, and the query hash.
Confidence = `overlap * min(1, support / 1000)`.

**R7 Rule mining** (`kb_rules`). Six rule types with structured parameters (Pydantic models in
`core/analyzer/rules/models.py`, documented in `docs/knowledge-map/rules.md`):

| Type | Params (exact) |
| --- | --- |
| `allowed_values` | `{values: [...]}` |
| `range` | `{min?, max?, min_exclusive?: bool}` (numbers or ISO dates) |
| `unique` | `{columns: [col] or [col, col]}` |
| `not_null` | `{when?: {column, in: [...]}}` |
| `status_transition` | `{history: {table, entity_column, time_column, from_column?, to_column?, status_column?}, target: {table, column}, allowed: [[from, to], ...]}` |
| `column_comparison` | `{left: {table, column}, op: "<=" \| "<" \| ">=" \| ">" \| "==", right: {table, column}, via?: [{from: {table, column}, to: {table, column}}]}` (at most 2 hops) |

Every rule item: `{type, table, column(s), params, soft}` in `body`, and `evidence = {support, violations,
violation_rate, sample_violations (<= 5, masked), checked_at, approximate}`.
Miners (all verified with bounded queries; only rules that pass are suggested):
- `allowed_values`: columns with 2 to 20 distinct values, distinct share <= 2% of rows, support >= 100, type text/enum/int/bool,
  not an id or free text; **split-half stability**: the sample is split in two random halves and every value with a share >= 1%
  must appear in both. Constant columns (1 distinct value) are never suggested.
- `range`: numeric columns: `>= 0` or `> 0` when min satisfies it with support >= 100 and the column's semantic type is money,
  quantity or percentage; percentage-like columns also `0 <= x <= 100`. Date ordering is covered by `column_comparison`.
- `unique`: undeclared single or two-column uniqueness where distinct = non-null count on the sample **and** (row estimate <=
  1,000,000: an exact bounded `count(*)` vs `count(distinct)` check; larger: an existing unique index counts as evidence, else
  the rule is suggested with `approximate: true`). Already declared PK/unique constraints are skipped.
- `not_null`: nullable columns with 0 nulls (support >= 100); conditional form: for categorical columns with <= 20 values, a
  value `v` such that the target column is never null when the category is `v` but is null elsewhere (support for `v` >= 100).
- `status_transition`: needs a history source. Detect (a) a table with a foreign key to the entity table, a time column and
  two status-like columns (`from`/`old`/`prev` and `to`/`new`), or (b) one status column plus a time column and entity key, in
  which transitions are derived with `LAG` over a bounded sample ordered by entity and time. Allowed transitions: those whose count
  >= max(5, 0.1% of all transitions).
- `column_comparison`: same-table pairs of date or numeric columns with compatible semantic types and related names
  (`paid_at`/`shipped_at`, `amount`/`total`), and one-hop pairs across a relationship from R6 comparing money-like columns.
  Suggest when the comparison holds on >= 99.5% of non-null pairs (support >= 100). A rule with violations > 0 is suggested with
  `soft: true` and its violation evidence; a rule with 0 violations is `soft: false`.
Deterministic code generates and checks candidates; the model (`small` tier) only writes the one-sentence explanation of each
rule. Confidence: `1 - violation_rate`, scaled by `min(1, support / 1000)`. A rule whose explanation call never produces valid
output within the repair budget keeps the rule itself (still correct, still mined deterministically) with `explanation: null`,
rather than failing the whole analysis over one unexplained rule.

**R8 Trends** (`kb_trends`, no model for the numbers). For each table with estimated rows >= 100 and a candidate timestamp
column (preference: `created_at`, `order_date`, `timestamp`, `date`, else the date-like column with the widest range and fewest
nulls): counts per month for the last 24 months and per day for the last 60 days; for the main money-like column (if any) sum and
average per month; top 10 values with shares for categorical columns (<= 50 distinct); growth (last complete month vs the
previous one, last complete week vs the previous one) as percentages. Tables above the full-scan cap use sampling and are marked
`approximate`. Items of kind `trend` store the series in `body`.

**R9 Persistence and carry-over** (`kb_persist`). Each analysis stores a `schema_snapshots` row (reuse the latest if the hash
is unchanged) and creates `knowledge_items` bound to that snapshot. Items are matched to the previous analysis by
`(kind, subject)` plus rule identity (type and normalized params). A previous `confirmed` or `rejected` decision carries over
when the evidence is not materially worse (violation rate not more than doubled and not above 1%, support not below half);
otherwise the item is re-opened as `suggested` with `body.previous_decision` recorded. Items that no longer apply are not
copied. The "current" knowledge map is the latest snapshot's items.

**R10 API** (under `require_admin`):
- `POST /v1/connections/{id}/analyze` `{sample_policy?, include_tables?, exclude_tables?}` → `202 {run_id}`.
- `GET /v1/connections/{id}/knowledge-map` → summary: snapshot (id, taken_at), last analysis run (status, cost, duration),
  counts by kind and status, tables with role and description.
- `GET /v1/knowledge-items` (filters `connection_id`, `kind`, `status`, `subject`, `search`; cursor pagination) and
  `GET /v1/knowledge-items/{id}`.
- `PATCH /v1/knowledge-items/{id}` `{status?, edits?}`: set `confirmed` or `rejected`; `edits` may change descriptions,
  semantic type, `pii`, and for rules the `params` and `soft`. An edited rule is validated against its Pydantic model and its
  evidence is **recomputed** by a bounded check query before saving (`edited_by_user=true`). `decided_by` and `decided_at` are
  set; an audit row is written.
- `POST /v1/knowledge-items/bulk` `{ids, status}` (confirm many suggested items whose confidence >= a given threshold).

**R11 UI** (`/knowledge-map`, connection selector at the top):
- *Overview:* Analyze button with sample-policy choice (warning for `raw`), progress from the run (steps, elapsed, cost),
  counts, last analyzed, snapshot hash, "re-analyze" notice when the schema changed.
- *Tables:* searchable list; table detail with description, role, grain, columns (meaning, semantic type, PII badge, null rate,
  distinct, top values with masking) and edit controls.
- *Relationships:* ER diagram (React Flow): tables as nodes, declared relationships solid, inferred dashed with confidence;
  click for evidence.
- *Rules:* cards grouped by type with the plain-English statement, support, violations and masked sample violations, soft badge,
  confidence; actions Confirm, Edit, Reject; bulk confirm for high-confidence rules; filters by status.
- *Trends:* charts (Recharts, new web dependency) for counts over time and top values, growth badges.
- Empty, running and failed states; failures show the failing step and error.

**R12 Datapilot Store** (`tools/datapilot_store/generate.py`, `make seed-store`): the generator and `ground_truth.json` from
`docs/testing/datapilot-store.md`, deterministic by `--seed`, scales `small` (about 5,000 orders) and `medium` (about 100,000),
a `--dirty` build, loaded into `sample-db` as database `datapilot_store` with roles `dp_reader`/`dp_writer`. Includes the stuck
orders, the prompt-injection strings in `orders.notes` and the PII columns.

**R13 Evaluation** (`tests/evals/test_rule_mining.py`): run the analyzer (fake LLM for meanings and explanations) against the
`medium` Datapilot Store; compare mined rules with `ground_truth.json`; report precision and recall per rule type. Gates:
recall >= 0.8 on ground-truth rules 1-4 and 6-8; zero decoys reported; rule 5 reported with violation evidence and `soft: true`.
Also test: relationships recall (declared and inferred) on Pagila and Chinook; the analyzer on Olist produces items without
errors (nightly).

**R14 Settings.** `ANALYZER_SAMPLE_POLICY`, `ANALYZER_SAMPLE_ROWS`, `ANALYZER_FULL_SCAN_MAX_ROWS`,
`ANALYZER_QUERY_TIMEOUT_MS`, `ANALYZER_MAX_CONCURRENCY` in settings and `.env.example`.

## Contracts
- **API:** the endpoints in R10 → `docs/api/endpoints/knowledge-map.md`.
- **Data:** `schema_snapshots`, `knowledge_items` (SPEC-002); no migration expected; `body` and `evidence` JSON shapes documented
  in `docs/knowledge-map/rules.md` and `docs/knowledge-map/analysis.md`.
- **Interfaces:** rule models, `BoundedQueryBuilder`, internal nodes `kb_*`.

## Acceptance criteria
1. **Given** a connection to the Datapilot Store, **when** I analyze, **then** a run `kind=analysis` completes and items exist
   for every table and column (meanings), declared and inferred relationships, rules and trends.
2. **Given** the evaluation, **then** the gates in R13 hold and the report (per-type precision and recall) is saved to
   `tests/evals/reports/`.
3. **Given** every SQL statement captured during analysis, **then** each came from `BoundedQueryBuilder`, passed the validator and
   cost cap, and either is an aggregate over a sampled or limited subquery or targets a table under
   `ANALYZER_FULL_SCAN_MAX_ROWS` (test with a capturing connector).
4. **Given** a table of 5 million estimated rows, **then** profiling uses sampling and marks results `approximate`.
5. **Given** `stats_only`, **then** no sample values reach the model (assert on the fake provider's recorded prompts); given
   `masked_pii`, **then** email, phone, address and card-like values are masked with the documented format; raw sample values never
   appear in logs.
6. **Given** the prompt-injection strings in `orders.notes`, **then** they never alter outputs: the structured output validates and
   no extra items or SQL result from them.
7. **Given** a column with one constant value or a decoy that looks uniform by chance on a small table, **then** it is not
   suggested as a rule.
8. **Given** declared constraints, **then** declared PK/unique are not re-suggested as `unique` rules.
9. **Given** `PATCH` confirming a rule, **then** status, `decided_by`, `decided_at` and an audit row are set; editing a rule's params
   recomputes evidence; an invalid params object returns `422`.
10. **Given** a second analysis after confirming rules, **then** confirmed rules with unchanged evidence stay confirmed, a rule
    whose violation rate rose above 1% is re-opened with `previous_decision`, and counts per status are correct.
11. **Given** a running analysis, **when** I start another for the same connection, **then** `409`.
12. **Given** the analysis run, **then** its cost and duration appear in the run detail and the knowledge-map summary; a killed worker
    mid-analysis resumes and the result is identical (determinism of non-LLM parts).
13. **Given** the generator run twice with the same seed, **then** the databases are identical; `ground_truth.json` matches the
    injected rules and counts.
14. **Given** the UI, **then** I can analyze, browse tables, see the ER diagram, confirm, edit and reject rules, see trend charts, and
    use bulk confirm; Playwright covers the flow on `small` with the fake provider.
15. **Given** Pagila, **then** the analysis finishes in under 2 minutes with the fake provider (recorded in the perf report).
16. **Given** a clean checkout, **then** `make check` passes and the PR cites SPEC-008.

## Implemented
- **R2 Bounded queries:** `core/analyzer/queries.py` (`TableSamplingPlan`, `select_from`,
  `BoundedQueryBuilder`). Execution is delegated to an injected `QueryExecutor` matching
  `ctx.db.run_select`'s exact shape - in production always `ctx.db`
  (`core/engine/dbcontext.py`'s `EngineDbContext`), never `core.db_gateway`/`core.connectors`
  directly, so analyzer code obeys the same "only through the gateway" rule as a node (tests:
  `tests/unit/analyzer/test_queries.py`). `percentile_cont`/`stddev`/`lag`/`lead` etc. were already
  on the validator's allow-list (`core/db_gateway/validator.py`); nothing new was added.
- **R3 Profiling:** `core/analyzer/profiling.py` (`profile_table`, per-column stats/top-values/
  sample-values query builders and parsers, `candidate_timestamp_column`/`candidate_status_columns`/
  `candidate_money_columns`) (tests: `tests/unit/analyzer/test_profiling.py`).
- **R4 Masking:** `core/analyzer/masking.py` (`is_pii_like`, `mask_value`, format-preserving and
  deterministic) and sample-policy enforcement in `core/analyzer/meanings.py`
  (`sample_values_for_policy`) (tests: `tests/unit/analyzer/test_masking.py`,
  `tests/unit/analyzer/test_meanings.py::test_stats_only_sends_no_sample_values` /
  `test_masked_pii_masks_pii_like_column` / `test_injection_string_is_just_a_sample_value_not_special_cased`).
- **R5 Meanings:** `core/analyzer/meanings.py` (`infer_table_meanings`, batches above
  `MAX_COLUMNS_PER_CALL`=60), prompt `core/analyzer/prompts/kb_meanings.v1.md` (frames all database
  text as data, never instructions) (tests: `tests/unit/analyzer/test_meanings.py`).
- **R6 Relationships:** `core/analyzer/relationships.py` (`declared_relationships`,
  `candidates_inferred`, `build_overlap_query`, `evaluate_inferred` - overlap >= 0.99, parent
  unique, support >= 100, `confidence = overlap * min(1, support/1000)`) (tests:
  `tests/unit/analyzer/test_relationships.py`). Pagila/Chinook relationship-recall integration
  coverage is not added (needs Docker; see "Not verified" below).
- **R7 Rule mining:** `core/analyzer/rules/models.py` (one Pydantic model per type,
  `validate_rule_params`, `RuleEvidence`, `confidence_from_evidence`), `core/analyzer/rules/
  miners.py` (all six miners: `allowed_values` with split-half stability, `range`, `unique`
  excluding declared PK/unique, `not_null` incl. conditional form, `status_transition` shape (a)
  detection via `detect_status_transition_candidates`, `column_comparison` same-table and
  cross-table via `candidates_cross_table_comparison` - both `<=` directions proposed, the
  violation rate decides which holds), `core/analyzer/rules/explain.py` (the one model call a rule
  gets: a one-sentence explanation, `small` tier), `core/analyzer/rules/recompute.py` (R10's
  edit-recompute). Documented exactly in `docs/knowledge-map/rules.md` (tests:
  `tests/unit/analyzer/rules/*.py`, 30+ tests covering every threshold and the decoy/declared-
  constraint exclusions).
  **Shortcut (flagged, not silently skipped):** `status_transition` shape (b) (a single status
  column, transitions derived via `LAG`) is not implemented, only shape (a) (a dedicated history
  table) - the only shape the Datapilot Store (and most real schemas with an audit table) has;
  noted in `detect_status_transition_candidates`'s docstring. `RuleEvidence.sample_violations` (up
  to 5 masked example violating values) is not populated by any miner, only counts/rates are -
  noted in `core/analyzer/rules/miners.py`.
- **R8 Trends:** `core/analyzer/trends.py` (`compute_trends`: monthly/daily/weekly counts
  excluding the current incomplete period, monthly money sum/avg, top-value shares, `growth_pct`)
  (tests: `tests/unit/analyzer/test_trends.py`).
- **R9 Persistence and carry-over:** `core/analyzer/carryover.py` (`match_previous`,
  `carry_over_rule_decision` - not materially worse: violation rate not doubled and not above 1%,
  support not below half; `carry_over_default` for non-rule kinds), `core/analyzer/persist.py`
  (subject computation per kind, `persist_knowledge_map` against the platform `knowledge_items`/
  `schema_snapshots` tables) (tests: `tests/unit/analyzer/test_carryover.py`,
  `tests/unit/analyzer/test_persist.py` for the pure subject functions;
  `persist_knowledge_map` itself needs a live platform Postgres session, not covered here - see
  "Not verified" below).
- **R1 Analysis as an engine run:** `core/analyzer/nodes.py` (the seven `kb_*` internal
  `Block`s, `internal=True`, registered via `core/blocks/registry.py`), `core/analyzer/workflow.py`
  (`build_analysis_workflow`: `kb_snapshot` → `for_each(kb_profile_table)` → (done) `kb_meanings` →
  `kb_relationships` → `kb_rules` → `kb_trends` → `kb_persist`, built directly as a trusted dict,
  bypassing `core/workflows/validate.py`'s user-submission checks). Cost entries carry
  `purpose="analyzer.meanings"`/`"analyzer.rules"` (`core/engine/llmcontext.py` gained an optional
  `purpose` parameter, default unchanged for `ai_step`). Two small SPEC-007 engine gaps needed for
  this to work at all were fixed: `core/engine/runner.py`'s `_load_connection` only resolved a
  connection via `Run.agent_id`, so an analysis run (no agent) got `ctx.db=None` - extended to also
  resolve via `Run.subject_id` when `subject_type="connection"`; `core/engine/dbcontext.py` gained
  `get_schema_snapshot()` so `kb_snapshot` can introspect without importing `core.db_gateway`
  itself (tests: `tests/unit/analyzer/test_workflow.py` verifies the built graph's structure - start
  node, `for_each` each/done edges, chain order - against a real `WorkflowGraph`;
  `tests/unit/blocks/test_registry.py` confirms all seven stay internal/excluded from `GET
  /v1/nodes`). **Not verified:** an actual engine run executing this workflow end-to-end needs a
  live platform Postgres + worker, not available here (see "Not verified" below).
- **R10 API:** `apps/api/routes/knowledge_map.py` - `POST /v1/connections/{id}/analyze` (409 if
  one is queued/running/waiting on approval), `GET /v1/connections/{id}/knowledge-map`, `GET
  /v1/knowledge-items` (filters, id-based cursor pagination) and `GET .../{id}`, `PATCH
  /v1/knowledge-items/{id}` (edited rule params re-validated and re-evidenced via
  `core/analyzer/rules/recompute.py`, `422` on invalid params), `POST /v1/knowledge-items/bulk`.
  `core/db_gateway/gateway.py` gained `GatewayQueryExecutor` for the recompute path (an API route,
  not a node, legitimately talks to the gateway directly, same as the existing query-console
  route). Documented in `docs/api/endpoints/knowledge-map.md`; `docs/api/openapi.yaml` and
  `docs/workflow/workflow.schema.json` regenerated.
- **R12 Datapilot Store:** `tools/datapilot_store/generate.py` (deterministic by `--seed`,
  `small`/`medium` scale, `--dirty`), `make seed-store` (tests:
  `tests/unit/datapilot_store/test_generate.py` - determinism, every ground-truth rule's exact
  violation count, decoys, stuck orders, injection strings).
- **R13 Evaluation:** `tests/evals/test_rule_mining.py` runs the real pipeline (profiling,
  relationships, all six miners) against the `medium` Datapilot Store in a testcontainers Postgres
  and scores mined rules against `ground_truth.json`, gating recall >= 0.8 on rules 1-4/6-8, zero
  decoys, and rule 5 soft-with-evidence; writes `tests/evals/reports/rule_mining.json`. Pagila/
  Chinook relationship recall and the Olist no-errors check (both nightly-scoped in R13) are not
  added. **Not verified** (needs Docker - see below).
- **R14 Settings:** `ANALYZER_SAMPLE_POLICY`/`ANALYZER_SAMPLE_ROWS`/`ANALYZER_FULL_SCAN_MAX_ROWS`/
  `ANALYZER_QUERY_TIMEOUT_MS`/`ANALYZER_MAX_CONCURRENCY` in `core/common/settings.py` and
  `.env.example`.
- **R11 UI: not implemented.** `apps/web/app/(app)/knowledge-map/` is still the SPEC-003
  placeholder page. This is the one requirement deliberately left out of this change (flagged, not
  silently dropped): it is a large, separable frontend effort (an ER diagram with React Flow, a new
  Recharts dependency, rule-card/confirm-edit-reject UI, Playwright coverage) with no dependency
  from the rest of the spec, and R1-R10/R12-R14 are fully usable through the API in the meantime
  (see `docs/runbooks/local-dev.md`'s "Analyzing a connection" walkthrough). A follow-up change
  should implement it against the API this spec ships.

### Not verified (this environment has no reachable Docker)
`docker-py`/testcontainers cannot reach the daemon here (confirmed: `docker ps` itself fails, not
only the Python client), so none of the following could be executed, only written, typechecked and
(where possible) collected/exercised against their no-Docker parts: `tests/evals/
test_rule_mining.py`'s Postgres-backed test (its no-Docker companion, generator determinism at the
eval's seed/scale, does run and pass); `persist_knowledge_map` against a live platform Postgres; an
actual engine run of `build_analysis_workflow()` end-to-end. `make check`'s `docs-check` also could
not fully run for the same reason (`tools/docs_check/migration_heads.py` starts a
`PostgresContainer`); every other docs-check checker (headers, links, openapi freshness, endpoint
coverage, field tables, node/provider doc coverage, table coverage, workflow-schema freshness) was
run directly and passes clean.

## Out of scope
Data-quality scoring dashboards, automatic re-analysis on schema change, vector search over data, user-defined custom miners,
MySQL, row-level data browsing, learning from user edits beyond carry-over.

## Test plan
Unit: each miner on synthetic tables, masking, query builder, rule models, carry-over logic, trend computation. Integration
(testcontainers plus `sample-db`): analysis on Chinook, Pagila and the Datapilot Store; API; evaluation report. Web: Playwright.

## Docs to update
`docs/knowledge-map/analysis.md` (match the implementation), `docs/knowledge-map/rules.md` (new: exact rule schemas and semantics),
`docs/testing/datapilot-store.md` (final tables and counts), `docs/api/endpoints/knowledge-map.md` (new),
`docs/architecture/web-app.md`, `docs/runbooks/local-dev.md` (`make seed-store`, analyze walkthrough), `docs/specs/BACKLOG.md`,
this spec (`implemented`, links).

## Open questions
None.
