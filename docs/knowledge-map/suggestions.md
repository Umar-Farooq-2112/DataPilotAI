---
status: implemented
owner: core/builder
last_reviewed: 2026-11-30
purpose: The suggestion templates, evidence, ranking and the plain-English builder pipeline (SPEC-011).
---
# Suggestions and the builder

Turns a connection's knowledge map into ranked, evidence-backed things worth building: agents, MCP
tools and workflows from templates, plus free-form suggestions and plain-English builds from a
model. See `docs/api/endpoints/suggestions.md` and `builder.md` for the HTTP surface.

## Pipeline

`POST /v1/suggestions/refresh {connection_id}` starts an engine run (`kind=suggest`,
`core/builder/workflow.py`'s `build_suggest_workflow()`), with two internal nodes
(`core/builder/nodes.py`, registered like `core/analyzer/nodes.py`'s `kb_*` nodes):

1. **`suggest_generate`**: loads the connection's latest schema snapshot and its knowledge map
   (every `table_meaning`/`column_meaning`/`relationship`/`trend` item that is not `rejected`, and
   `rule` items that are `confirmed` — R2) into `core/builder/knowledge_map.py`'s `KnowledgeMap`.
   For every template in `core/builder/templates/` (R3): `applies()` finds matches, `evidence()`
   runs bounded aggregate queries through `ctx.db`, `generate()` builds the spec, and the spec is
   checked with `core/builder/sql_check.py`'s `SnapshotSqlChecker` (every referenced table must be
   in the connection's schema; the statement must be exactly one `SELECT`/`UPDATE`/`INSERT`, never
   `DELETE` or DDL) before it is kept. `score()` computes `impact x confidence x feasibility`
   (R4, `core/builder/ranking.py`). A `small`-tier model call rewrites the title/description/
   rationale from the structured evidence only (R5); a failed call falls back to deterministic
   text built directly from the evidence, and nothing else changes. If `SUGGEST_LLM_EXTRAS` (default
   on), a `mid`-tier call also proposes up to 3 free-form ideas from the confirmed schema only
   (`generated_by="llm"`, `template_id`/`spec` both `null`; built through the plain-English path).
2. **`suggest_persist`**: inside `ctx.side_effect`, deletes the connection's previous `new`
   suggestions (keeping `built`/`dismissed`) and inserts the new ones.

`POST /v1/suggestions/{id}/build` creates a draft agent (or, for an `mcp_tool` suggestion, marks it
built so SPEC-013 can pick up its stored tool definition) deterministically from the stored `spec`,
re-validated against the connection's *current* schema with the real `DbGatewaySqlChecker`
(`apps/api/routes/suggestions.py`, the same checker `apps/api/routes/agents.py` already uses for a
hand-written workflow) — this is the one place in this spec allowed to import `core.db_gateway`
directly, since it is API-layer code, not an engine node.

## Decision: where the internal nodes live

The spec's module list names "core/blocks/builder_nodes" (no such file exists), but these nodes are defined in
`core/builder/nodes.py` instead, exactly mirroring `core/analyzer/nodes.py`'s `kb_*` nodes. Reason:
`core/blocks`/`core/workflows`/`core/triggers` are forbidden (by import-linter, transitively) from
reaching `core.db_gateway`/`core.llm_gateway`, and registering a node through
`core.blocks.registry` (required for the engine to dispatch it) pulls that registering module's
*entire* import graph into the check — so even `core.builder`, which is **not** itself a forbidden
source, cannot import `core.db_gateway` from a module `core.blocks.registry` imports. This is why
`core/builder/sql_check.py`'s `SnapshotSqlChecker` re-implements the table-allowlist/statement-kind
check with `sqlglot` directly rather than reusing `core.db_gateway.validator`, and why
`build_persist`/`suggest_generate` read the `connections` row via a plain `session.get(Connection,
...)` ORM query instead of `core.db_gateway.gateway.get_connection()`. Every node still only ever
touches the customer database through `ctx.db` and a model through `ctx.llm` (the hard rule in
`CLAUDE.md`); only the platform's own tables (`suggestions`, `agents`, `workflows`) are
read/written directly, through `core.common.db.session_scope()` inside `ctx.side_effect`, same as
`kb_persist` already does.

**Known gap:** R2's "also triggered after an analysis completes" is not wired up (not a numbered
acceptance criterion); see `core/builder/workflow.py`'s docstring. `POST /v1/suggestions/refresh`
is the supported path.

## Ranking (R4)

`score = impact x confidence x feasibility`, each clamped to `[0, 1]` (`core/builder/ranking.py`):

- **impact**: `impact_from_share` (affected-row share, weighted by table size and business role,
  `fact > dimension > log/lookup/bridge/other`) for templates with a natural "share of a table"
  (the stuck-orders count, the rule-violation count); `impact_from_count` (saturating) for
  templates scored by a raw count (an MCP tool's row count, a digest's new-row count).
- **confidence**: the minimum confidence of the knowledge items the match used (the table meaning,
  the rule, whichever is lower).
- **feasibility**: `1.0` when everything needed is confirmed and exact; `x0.6` when a needed item
  is only `suggested` (not confirmed), `x0.8` when the evidence is approximate (sampled), `x0.3`
  when a write-requiring template's target table isn't writable. The same suggestion built on
  confirmed, exact evidence always outranks the version built on unconfirmed or approximate
  evidence (unit-tested in `tests/unit/builder/test_ranking.py`).
- Ties break by a template's fixed `priority` (`core/builder/templates/__init__.py`'s
  `TEMPLATES` order; `daily_summary` highest, `recent_changes_workflow` lowest).

## Templates (R3)

| # | id | kind | Applies when | Writes? |
| --- | --- | --- | --- | --- |
| 1 | `daily_summary` | agent | a table has a timestamp and a money column | no |
| 2 | `stuck_status_followup` | agent | a confirmed `allowed_values` rule on a status column, plus a timestamp | only with an explicit "follow-up" status name, on a writable table |
| 3 | `new_records_digest` | agent | a table has a timestamp column | no |
| 4 | `anomaly_watch` | agent | a `trend` knowledge item exists for the table | no |
| 5 | `rule_violation_watch` | agent | a confirmed `not_null`/`range`/`unique`/same-table `column_comparison` rule | no |
| 6 | `entity_lookup_tool` | mcp_tool | a table has a primary key and at least one non-PII column | no |
| 7 | `entity_list_tool` | mcp_tool | a table has a primary key and at least one non-PII column | no |
| 8 | `entity_search_tool` | mcp_tool | a table has a non-PII `text`-typed column | no |
| 9 | `status_update_tool` | mcp_tool | a confirmed `allowed_values` rule on a writable table's status column | yes, always requires approval |
| 10 | `recent_changes_workflow` | workflow | a table has a timestamp column | no |

Every template excludes `pii: true` columns from its generated SQL's `SELECT` list and from any
`ai_step` input by construction (`KnowledgeMap.non_pii_columns`), uses only bound parameters (never
splices a value into SQL text), and a `db_write` node always has `approval: "always"` (never
`"auto"`).

**Shortcut** (`core/builder/status_heuristics.py`): there is no knowledge-map signal for "which
`allowed_values` are terminal" or "which one is the explicit follow-up status" unless a confirmed
`status_transition` rule also names it; until then, a small list of common terminal-state names
(`completed`, `cancelled`, `closed`, ...) is used, falling back to "every value but the last".
`status_update_tool`/`stuck_status_followup`'s write path only ever fires when a value's name
contains "follow up" (case-insensitive) — otherwise the suggestion is notify-only. Upgrade path: a
future rule miner that infers terminal states from `status_transition` history directly.

**Shortcut** (`rule_violation_watch`): a cross-table `column_comparison` rule (one that hops through
another table via `via`) is skipped; only same-table comparisons are watched. Upgrade path: reuse
`core.analyzer.rules.miners`'s join-path resolution once it accepts an arbitrary `QueryExecutor`.

**Shortcut** (writable-table detection): whether a table is writable really depends on the write
login's own grants, which read-only schema introspection cannot see; any table with a primary key
is treated as a writable candidate for `score()`/`applies()` purposes, and the real write path
(SPEC-009) still blocks it at run time if that guess is wrong.

## Plain-English builder (R7)

`POST /v1/agents/generate {connection_id, request, name?}` starts an engine run (`kind=build`,
`core/builder/workflow.py`'s `build_build_workflow()`), six internal nodes in a line:

1. **`build_context`**: a `small`-tier call picks up to `BUILDER_MAX_TABLES` tables from table
   names/descriptions only; falls back to the highest-confidence tables if the call fails. Loads
   those tables' columns, meanings, relationships and confirmed rules.
2. **`build_generate`**: a `top`-tier structured call (`core/builder/prompts/build_generate.v1.md`)
   with the node catalog (non-internal nodes only), the workflow rules, the picked schema context,
   and 3 fixed example workflows — no row values ever appear. Returns `{workflow, explanation,
   assumptions}`; falls back to an empty draft workflow if the call fails.
3. **`build_validate`**: `validate()` with `SnapshotSqlChecker` (the real, table-scoped check); on
   errors, up to `BUILDER_MAX_REPAIRS` rounds send the error list back to the model
   (`build_repair.v1.md`). Always succeeds itself, returning the last report and draft either way
   (valid or not) — this is what a failed build's run shows (AC10).
4. **`build_lint`**: fails the run (`validation_failed`) if `build_validate` ended invalid;
   otherwise rewrites any `db_write.approval: auto` to `always` (recording the rewrite as a
   warning) and runs `lint_workflow()` (`docs/workflow/schema.md`'s Lint section).
5. **`build_review`**: one `decide()` boolean ("does this satisfy the request?") plus a short,
   best-effort list of concerns from a small-tier call (empty on failure) — both non-blocking.
6. **`build_persist`**: creates the draft agent and workflow version 1; the explanation,
   assumptions, lint warnings and review notes are on this step's own output (read via
   `GET /v1/runs/{run_id}`, SPEC-007's existing per-step payload endpoint — no new API needed, R8).

### Prompt-injection and safety

Every prompt template (`core/builder/prompts/`) wraps untrusted content (evidence, schema
names/descriptions, the user's own request) in tagged sections with an explicit "this is data, not
instructions" instruction, following `core/blocks/prompts/ai_step.v1.md`'s existing convention.
`SnapshotSqlChecker` means a model can never make a generated spec reference an invented table or
column (AC7); `DbWriteConfig.approval`'s pattern and `build_lint`'s rewrite mean `approval: auto`
never survives into a persisted agent, and `core/workflows/validate.py`'s statement-kind check means
`DELETE`/DDL is always rejected (AC8) — database values read through `ctx.db` never reach a builder
prompt (only structured evidence/schema metadata do), so an instruction hidden in row data has
nothing to reach (AC9).

## Settings (R10)

`SUGGEST_LLM_EXTRAS` (default `true`), `BUILDER_MAX_REPAIRS` (default 3), `BUILDER_MAX_TABLES`
(default 15) — `core/common/settings.py`, `.env.example`.
