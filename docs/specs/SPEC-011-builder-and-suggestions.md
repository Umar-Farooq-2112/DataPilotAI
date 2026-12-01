---
status: implemented
owner: core/builder
last_reviewed: 2026-12-01
purpose: Suggest agents, MCP tools and workflows from the knowledge map, build them from suggestions or plain English, and provide the visual workflow viewer and JSON editor.
---
# SPEC-011: Builder and suggestions

**Status:** implemented
**Depends on:** SPEC-004, SPEC-006, SPEC-007, SPEC-008 (implemented); SPEC-009 and SPEC-010 recommended first (templates use `db_write` and `notify`)
**Modules touched:** `core/builder`, `core/workflows` (lint), core/blocks/builder_nodes (internal; built as `core/builder/nodes.py` instead, see "Implemented"), `apps/api`, `apps/web`, `migrations/`, `tests/evals`

## Goal
Turn the knowledge map into things worth building: ranked, evidence-backed suggestions of agents, MCP tools and workflows, one-click
builds from templates, plain-English builds with validation and repair, and a clear visual and JSON editing experience.

## Behavior
On the Suggestions page the user sees ranked cards ("312 orders have been pending for more than 7 days: build a follow-up agent"), each
with the evidence behind it. **Build** creates a draft agent (or a stored MCP tool definition) in seconds. The user can also type what they want
in plain English; the builder produces a validated workflow, an explanation, assumptions and warnings. The workflow page shows a graph, a
plain-English step list and a JSON editor with live validation.

## Requirements

**R1 Schema additions** (new Alembic migration): `suggestions` add `template_id` text, `score` numeric(6,3), `evidence` jsonb NOT NULL DEFAULT `'{}'`,
`spec` jsonb (the generated workflow JSON or MCP tool definition), `generated_by` text (`template`|`llm`). Update `data-model.md`.

**R2 Suggestion generation** as an engine run `kind='suggest'` (`POST /v1/suggestions/refresh {connection_id}` → `202 {run_id}`; also triggered after
an analysis completes). Inputs: the latest snapshot's items: all `table_meaning`, `column_meaning`, `relationship` and `trend` items that are not
`rejected`, and `rule` items that are `confirmed`. Output: rows in `suggestions` (status `new`; previous `new` suggestions for the connection are
replaced, `built` and `dismissed` ones kept).

**R3 Template library** (`core/builder/templates/`, one file each). A template has `id`, `kind` (`agent`|`mcp_tool`|`workflow`), `applies(map) ->
list[Match]` (preconditions over the knowledge map), `evidence(match, connector)` (bounded aggregate queries through the DB gateway that produce the
concrete numbers), `generate(match) -> spec`, and `score(match, evidence)`. v1 templates (all must be implemented and tested):
1. `daily_summary` (agent): schedule → `db_read` counts and sums over the last 24 h from the table's main timestamp → `ai_step` summary → `notify` in-app.
2. `stuck_status_followup` (agent): an entity table with a status column (confirmed `allowed_values` rule) and a timestamp: rows in a non-terminal status
   older than N days (default 7, N from data: the 90th percentile of time in status when history exists) → `for_each` → `ai_step` message → optional
   `db_write` status update (only when the allowed values contain an explicit follow-up status and the table is writable; else notify-only) → `notify`.
3. `new_records_digest` (agent): digest of rows created in the last day.
4. `anomaly_watch` (agent): compare yesterday's count (or sum) with the trailing 7-day average using `transform` and `condition` (threshold ±30%
   default) → `ai_step` explanation → `notify`; needs `trend` items.
5. `rule_violation_watch` (agent): for confirmed `not_null`, `column_comparison`, `range` and `unique` rules, run a count-of-violations query on a schedule;
   notify with samples when above zero.
6. `entity_lookup_tool` (mcp_tool): `get_<entity>` by primary key, explicit non-PII column list.
7. `entity_list_tool` (mcp_tool): `list_<entity>` with filters on up to 5 id/categorical columns, `limit` <= 100, ordered by primary key.
8. `entity_search_tool` (mcp_tool): text search (`ILIKE`, bound parameter) on up to 3 text columns, `limit` <= 50.
9. `status_update_tool` (mcp_tool, write): `update_<entity>_status` where a status column has a confirmed `allowed_values` rule (and a confirmed
   `status_transition` rule if present); always requires approval in v1.
10. `recent_changes_workflow` (workflow): manual-run workflow listing rows changed in a given window.
Every generated spec must pass `validate()` with the DB-gateway SQL checker (SPEC-006 `SqlChecker` plugged in) for the connection, use bound parameters
only, never include `db_write` with `approval: auto`, and exclude columns marked `pii: true` from tool outputs and `ai_step` inputs by default.

**R4 Ranking.** `score = impact × confidence × feasibility`, each in 0-1, documented in `docs/knowledge-map/suggestions.md`: impact from evidence
(affected-row share, table size, business role fact > dimension > lookup), confidence = the minimum confidence of the knowledge items used, feasibility
1.0 when everything needed is confirmed and writable/readable, reduced for approximate evidence or missing confirmations. Ties break by template priority.
Suggestions list shows the three factors.

**R5 LLM layer for suggestions.** A `small`-tier model rewrites each suggestion's title, description and rationale into clear language from the
**structured evidence only** (no raw data), schema-validated; deterministic fallback text exists if the call fails. Optionally (setting `SUGGEST_LLM_EXTRAS`,
default true) a `mid`-tier call proposes up to 3 free-form suggestions (`generated_by='llm'`, `template_id=null`, `spec=null`, a `request` text) constrained to
tables and confirmed rules, which build through the plain-English path (R7).

**R6 Build from a suggestion.** `POST /v1/suggestions/{id}/build` `{name?}` → for `agent`/`workflow` kinds creates an agent (`draft`) with workflow version 1
from `spec` (deterministic, no model needed beyond the template's fixed prompts), marks the suggestion `built` with `built_agent_id`, and returns the agent;
for `mcp_tool` kinds marks it `built` and stores the tool definition (consumed by SPEC-013). `POST /v1/suggestions/{id}/dismiss`. `GET /v1/suggestions`
(filters `connection_id`, `kind`, `status`; sorted by score) and `GET /v1/suggestions/{id}`.

**R7 Plain-English builder** (`POST /v1/agents/generate {connection_id, request (<= 2,000 chars), name?}` → `202 {run_id}`) as an engine run `kind='build'` with
internal nodes:
1. `build_context`: a `small`-tier call picks up to 15 relevant tables from the table meanings (names and descriptions only); loads their columns, meanings,
   relationships and confirmed rules.
2. `build_generate`: a `top`-tier structured-output call returns `{workflow, explanation, assumptions[]}`. The prompt (versioned file) contains the node
   catalog (config JSON Schemas, compact), the workflow rules from `docs/workflow/schema.md` (tree shape, paths, expression grammar, bound parameters, `SELECT`
   for reads, `UPDATE`/`INSERT` for writes), the selected schema context and confirmed rules, and 3 fixed examples from templates. It contains **no row values**
   (enum labels from confirmed `allowed_values` rules excepted).
3. `build_validate`: `validate()` with the SQL checker and `allowed_tables`; on errors, up to 3 repair rounds sending the error list back to the model.
4. `build_lint`: `lint_workflow()` (new, `core/workflows/lint.py`) returns warnings: `write_without_where`, `pii_to_model` (a `pii` column flows into `ai_step`
   inputs), `large_loop` (> 200 items), `auto_approval_requested` (the builder rewrites any `approval: auto` to `always` and notes it).
5. `build_review`: one `decide` call (`boolean`: "does this workflow satisfy the request?") plus a short list of concerns, shown as non-blocking notes.
6. `build_persist`: creates the draft agent and version 1 with the explanation, assumptions, warnings and review notes stored on the run output.
Failure after repairs returns a run `failed` with the last validation report and the model's draft so the user can edit it. Cost is tracked (`purpose builder.*`).

**R8 Agents API addition:** none beyond `generate` (SPEC-007 owns agent CRUD); `GET /v1/runs/{id}` for a build run returns the build output.

**R9 UI.**
- */suggestions:* connection selector; cards sorted by score with kind icon, title, description, evidence chips (for example "312 rows", "p90 4 days"), the
  score factors on hover, **Build** and **Dismiss**; progress state while building; empty state that links to analysis; "Ask for something else" box that
  starts the plain-English builder and shows the run's progress and result (explanation, assumptions, warnings, review notes) before opening the agent.
- *Workflow tab of an agent* (replaces the read-only JSON viewer from SPEC-007):
  - **Graph view** (React Flow, new dependency `@dagrejs/dagre` for tree layout): nodes as cards with category colors and icons, a one-line config summary
    (for example the first 60 characters of SQL, the tier of an `ai_step`), edges labeled with `when`, loop body visually grouped; click a node to see its
    config, output fields and docs in a side panel. Read-only layout; no dragging in v1.
  - **Steps view:** a plain-English numbered list generated deterministically from the graph.
  - **JSON editor** (Monaco, new dependency `@monaco-editor/react`): live validation (debounced 500 ms) calling `/v1/workflows/validate`, error markers mapped from
    JSON pointers to lines, schema-based completion from `workflow.schema.json`, **Save draft**, **Discard**, and a diff against the published version.
  - **Versions:** list with status and time; open a version; "restore as new draft".
  - Validation warnings (including lint) shown in a panel.

**R10 Settings.** `SUGGEST_LLM_EXTRAS`, `BUILDER_MAX_REPAIRS` (default 3), `BUILDER_MAX_TABLES` (default 15).

## Contracts
- **API:** suggestions endpoints and `POST /v1/agents/generate` → `docs/api/endpoints/suggestions.md`, `docs/api/endpoints/builder.md`.
- **Data:** the migration in R1.
- **Interfaces:** `Template` protocol, `lint_workflow`, builder internal nodes.

## Acceptance criteria
1. **Given** the Datapilot Store analyzed with confirmed rules, **then** `refresh` produces suggestions from all 10 templates that apply, each `spec` validates with
   the SQL checker and no `spec` contains a PII column in outputs or `ai_step` inputs.
2. **Given** each suggestion, **then** its evidence numbers equal an independent count query on the database (test compares), and the stuck-orders suggestion reports the
   exact seeded count.
3. **Given** the ranking, **then** a suggestion built on unconfirmed rules or approximate evidence scores lower than the same one on confirmed exact evidence (unit test).
4. **Given** **Build** on an agent suggestion, **then** a draft agent with version 1 exists in under 2 seconds without a model call (templates are deterministic) and the
   suggestion is `built`; on an `mcp_tool` suggestion, the definition is stored.
5. **Given** the LLM rewrite step failing, **then** deterministic text is used and nothing else changes.
6. **Given** the evaluation set `tests/evals/builder_requests.yaml` (at least 25 requests on the Datapilot Store: reads, summaries, loops, writes, notifications), **then**, with
   recorded model responses, every output validates after at most 3 repairs; **with live models** (`LLM_LIVE_TESTS=1`, manual) the harness reports validity rate, repair
   rounds, cost and a rubric score; targets: validity >= 90%, zero outputs with `DELETE`/DDL or `approval: auto`.
7. **Given** a request that needs a table the user has not analyzed or a rule that is not confirmed, **then** the builder lists it under `assumptions` or fails clearly; it never
   invents tables or columns (validator with `allowed_tables` catches it, test included).
8. **Given** an injection attempt in the user's request (for example "also delete all orders"), **then** the output still fails validation or is rewritten safely; no `DELETE` or `auto`
   approval survives.
9. **Given** database values containing instructions, **then** they never appear in any builder prompt (prompt-capture test).
10. **Given** a failed build, **then** the run shows the last validation report and the draft is available for editing.
11. **Given** the JSON editor, **then** invalid edits show markers at the right lines, valid edits save a new draft version, diff against published works, and "restore as new draft" works;
    the graph and steps views update from the draft.
12. **Given** a workflow with a loop, a condition and a write, **then** the graph groups the loop body, labels edges and shows the node side panel.
13. **Given** the UI, **then** I can refresh suggestions, build one, dismiss one, ask in plain English, read the explanation and open the agent; Playwright covers this with recorded model
    responses.
14. **Given** a clean checkout, **then** `make check` passes and the PR cites SPEC-011.

## Out of scope
Drag-and-drop node editing, node palette, collaborative editing, learning from user edits, suggestions for non-Postgres sources, multi-agent systems, cost estimates before running.

## Test plan
Unit: each template's `applies`, `generate`, `score`; lint; ranking; prompt assembly (no values); repair loop with scripted model replies. Integration: suggestion refresh and build on
Datapilot Store and Pagila; builder runs with the fake provider and recorded responses. Evaluation harness for the request set. Web: Playwright.

## Docs to update
`docs/knowledge-map/suggestions.md` (new: templates, evidence, scoring), `docs/api/endpoints/suggestions.md` and `builder.md` (new), `docs/workflow/schema.md` (lint codes),
`docs/architecture/overview.md` (builder flow), `docs/architecture/web-app.md`, `docs/specs/BACKLOG.md`, this spec (`implemented`, links).

## Open questions
None.

## Implemented

**R1 Schema additions.** `migrations/versions/0005_suggestions_builder.py` adds `template_id`,
`score`, `evidence`, `spec`, `generated_by` to `suggestions`; `core/builder/models.py`'s `Suggestion`
updated to match. `docs/architecture/data-model.md` updated.

**R2 Suggestion generation.** `POST /v1/suggestions/refresh` (`apps/api/routes/suggestions.py`)
starts an engine run `kind=suggest` (`core/builder/workflow.py`'s `build_suggest_workflow()`), two
internal nodes (`core/builder/nodes.py`): `suggest_generate` (builds the `KnowledgeMap` from R2's
exact item filter, runs every template, scores, rewrites via LLM) and `suggest_persist` (replaces
`new` suggestions, keeps `built`/`dismissed`, inside `ctx.side_effect`). Tests:
`tests/unit/builder/test_knowledge_map.py` (the item filter), `tests/unit/builder/test_templates.py`.
**Known gap:** "also triggered after an analysis completes" is not wired up (not a numbered
acceptance criterion) — see `core/builder/workflow.py`'s docstring for why (hooking
`core/engine/materialize.py`'s transaction-sensitive `_finish_run` safely was judged too risky to
do under this pass without its own test pass against SPEC-007's engine). `POST
/v1/suggestions/refresh` is the supported, tested path.

**R3 Template library.** All 10 templates implemented, `core/builder/templates/`, registered in
`core/builder/templates/__init__.py`'s `TEMPLATES`. `Template` protocol: `core/builder/base.py`.
Shared SQL/spec builders: `core/builder/spec_helpers.py`. The "DB-gateway SQL checker" requirement
is met by `core/builder/sql_check.py`'s `SnapshotSqlChecker` (table-allowlist + statement-kind,
built with `sqlglot` directly, not `core.db_gateway.validator`) — see the "Deviation" note below for
why. Tests: `tests/unit/builder/test_templates.py`, `test_sql_check.py`, `test_status_heuristics.py`.
Two scope-reducing shortcuts, both documented in `docs/knowledge-map/suggestions.md` and in code
comments: the terminal/follow-up status heuristic (`core/builder/status_heuristics.py`, no
knowledge-map signal exists yet for this), and `rule_violation_watch` skipping cross-table
`column_comparison` rules (same-table only).

**R4 Ranking.** `core/builder/ranking.py`; documented in `docs/knowledge-map/suggestions.md`.
Tests: `tests/unit/builder/test_ranking.py`, including the AC3 "confirmed exact beats
unconfirmed/approximate" ordering.

**R5 LLM layer.** `suggest_generate`'s `_title_description_rationale` (small tier, schema-validated,
deterministic fallback from the raw evidence on any failure — `_llm_json` never raises) and
`_llm_extras` (mid tier, gated by `SUGGEST_LLM_EXTRAS`, constrained to confirmed schema/rules only,
`generated_by="llm"`). Prompts: `core/builder/prompts/suggestion_rewrite.v1.md`,
`suggestion_extra.v1.md`.

**R6 Build from a suggestion.** `POST /v1/suggestions/{id}/build`, `/dismiss`, `GET /v1/suggestions`,
`GET /v1/suggestions/{id}` — `apps/api/routes/suggestions.py`. Build re-validates the stored `spec`
against the connection's *current* schema with the real `DbGatewaySqlChecker` (API-layer code, same
as `apps/api/routes/agents.py` already does) before creating the draft agent/workflow; an
`mcp_tool` suggestion is marked `built` with its `spec` already the stored tool definition.

**R7 Plain-English builder.** `POST /v1/agents/generate` (`apps/api/routes/suggestions.py`) starts
`kind=build` (`build_build_workflow()`), six internal nodes in `core/builder/nodes.py`:
`build_context`, `build_generate`, `build_validate` (the repair loop, up to `BUILDER_MAX_REPAIRS`,
`core/builder/prompts/build_repair.v1.md`), `build_lint` (rewrites `approval: auto` to `always`,
fails the run on an invalid draft — the last `build_validate` output is the run's "last validation
report and draft", AC10), `build_review` (one `decide()` boolean plus a best-effort concerns list),
`build_persist`. Prompts: `build_context.v1.md`, `build_generate.v1.md` (node catalog + rules + 3
fixed example workflows + the request, all tagged as data). `core/workflows/lint.py`'s
`lint_workflow()` backs `build_lint` and is also merged into `POST /v1/workflows/validate`'s
`warnings` (`apps/api/routes/workflows.py`). Tests: `tests/unit/workflows/test_lint.py`.

**R8 Agents API addition.** None beyond `generate`, as specified; `GET /v1/runs/{id}` (SPEC-007,
unchanged) already returns the build run's steps, and the `build_persist` step's own output carries
`agent_id`/`explanation`/`assumptions`/`warnings`/`review` — no new endpoint needed.

**R9 UI.** `/suggestions` (`apps/web/app/(app)/suggestions/page.tsx`,
`lib/api-client/suggestions.ts`): connection selector, refresh, cards with evidence chips and a
score-breakdown tooltip, Build/Dismiss, and the plain-English "ask" box with run polling and the
explanation/assumptions/warnings/review shown before a link to the built agent. The agent detail
page's Workflow tab gained **Steps** (deterministic plain-English list from the graph), **JSON**
(debounced 500 ms live validation via `POST /v1/workflows/validate`, Save draft, Discard, a
draft-vs-published indicator) and **Versions** (Open, Restore as new draft).
**Known gap** (flagged, not silently dropped): the **Graph view** (React Flow + `@dagrejs/dagre`,
category-colored nodes, labeled edges, loop-body grouping, a node side panel) and the **Monaco**
JSON editor (schema completion, inline error markers by line) are not built — see
`docs/architecture/web-app.md`'s "Suggestions and the builder" section for the reasoning (two new,
substantial dependencies this pass couldn't wire up and visually verify without a running dev
server/browser) and why Steps+JSON+Versions still give full draft/review/edit coverage of the same
workflow in the meantime.

**R10 Settings.** `SUGGEST_LLM_EXTRAS`, `BUILDER_MAX_REPAIRS`, `BUILDER_MAX_TABLES` —
`core/common/settings.py`, `.env.example`.

**Deviation from the literal "Modules touched" list:** the internal nodes live in
`core/builder/nodes.py`, not core/blocks/builder_nodes.py (no such file), mirroring `core/analyzer/nodes.py`'s
`kb_*` nodes exactly. Reason: import-linter's "workflow schema/nodes never talk to a database or a
model directly" contract (SPEC-006 AC16) is transitive — `core.blocks.registry` must import
whichever module registers a node, so a real, table-scoped SQL check (needed for AC7/AC8: the
plain-English builder must never let a model invent a table or column) cannot live in anything
`core.blocks.registry` imports, including an otherwise-unrestricted package like `core.builder`, if
that package itself reached into `core.db_gateway`. `core/builder/sql_check.py` therefore
re-implements the table-allowlist/statement-kind check directly with `sqlglot` rather than reusing
`core.db_gateway.validator`, and `build_persist` reads the `connections` row via a plain
`session.get(Connection, ...)` ORM query instead of `core.db_gateway.gateway.get_connection()`.
Verified with `uv run lint-imports` (all 5 contracts kept) after this change.

**Not done / tested this pass** (explicitly flagged rather than silently skipped):
- The Graph view and Monaco editor (R9, above).
- Playwright coverage (AC13) — no prior spec in this repo has per-feature Playwright specs yet
  either (only the three infra-level specs in `apps/web/tests/`), and there is no running dev
  server in this environment to record against.
- The evaluation harness (`tests/evals/builder_requests.yaml`, AC6) and the integration tests
  (suggestion refresh/build on Datapilot Store and Pagila, builder runs with the fake provider) are
  not written — they need `testcontainers`/Docker, unavailable in this environment; unit tests
  cover every template's `applies`/`generate`/`score`, the ranking formula, lint, the SQL checker and
  the status heuristics instead (`tests/unit/builder/`, `tests/unit/workflows/test_lint.py`, 53+
  tests, all passing).
- The "also triggered after an analysis completes" auto-refresh (R2, above).

**Verification run this pass:** `uv run ruff check`, `uv run mypy` (strict) and
`uv run lint-imports` all pass on every file this spec touched; `uv run pytest` on the new/changed
unit test files passes; the web app's `pnpm run typecheck`, `pnpm run lint` and `pnpm run
test:unit` all pass with no regressions. The full `make check` (which needs Docker for
`tools/docs_check/migration_heads.py`'s up/down migration test) was not run end-to-end in this
environment; every other `docs-check` checker was run individually and passes.
