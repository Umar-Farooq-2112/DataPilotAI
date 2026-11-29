---
status: implemented
owner: core/workflows
last_reviewed: 2026-11-29
purpose: Define the workflow JSON model, validation, the expression language, the node registry and the 11 v1 node definitions (no execution yet).
---
# SPEC-006: Workflow schema and node catalog

**Status:** implemented
**Depends on:** SPEC-001, SPEC-002 (implemented)
**Modules touched:** `core/workflows`, `core/blocks` (definitions only), `core/triggers` (definitions only), `apps/api`, `tools/docs_check`, `tools/docs_gen`

## Goal
Make "a workflow" a precise, validated, versioned thing: a JSON format, a registry of node types with typed
configs and outputs, a safe expression language and a validator that catches mistakes before anything runs. The
engine (SPEC-007) executes it; the builder (SPEC-011) and the editor produce it. This spec decides ADR-004.

## Behavior
A client submits a workflow JSON to `POST /v1/workflows/validate` and gets back either `valid: true` or a list of
precise errors (JSON pointer, code, message). `GET /v1/nodes` returns the catalog with each node's config JSON
Schema, output schema and an example, which the UI and the builder use. Nothing executes.

## Requirements

**R1 Workflow model** (`core/workflows/models.py`, Pydantic v2). Top level: `schema_version` (1), `name` (1-100
chars), `description` (optional), `trigger`, `budget` (optional `{max_usd_per_run}`), `nodes`, `edges`. Resolves a
mismatch in the earlier docs: **the trigger is a top-level object** (`{"type": "schedule"|"manual", "config": {...}}`),
not an entry in `nodes`. The catalog still lists `schedule` and `manual` (kind `trigger`) next to the nine block
nodes (kind `block`) so the palette shows 11 items. Nodes: `{id, type, version, config, label?}`. Edges:
`{from, to, when?}`. Limits: at most 50 nodes, 60 edges, JSON size 256 KB. Node ids match
`^[a-z][a-z0-9_]{0,39}$`. Unknown fields are rejected everywhere.

**R2 Graph shape rules (v1).** A workflow is a tree of chains:
- Exactly one **start node** (a node with no incoming edge); every node is reachable from it; no cycles; no
  self-loops; every node has **at most one incoming edge** (no merges or joins; parallel branches arrive in v2).
- A normal node has at most one outgoing edge, with no `when`.
- `condition` has at most one outgoing edge with `when: "true"` and one with `when: "false"` (at least one).
- `for_each` has exactly one edge with `when: "each"` (the first node of the per-item chain) and at most one with
  `when: "done"` (the chain that runs once after all items). Nodes reachable through `each` form the loop body;
  the body's chain must not connect back to nodes outside it.
- Edges to or from unknown ids, duplicate edges and a `when` value not allowed for the source node are errors.

**R3 Node registry and interface.** `core/blocks/base.py` defines the `Block` protocol from
`docs/architecture/overview.md` plus `NodeSpec` metadata: `type`, `kind` (`block` | `trigger`), `version`,
`category` (`trigger|data|ai|flow|human|output`), `display_name`, `description`, `side_effects`
(`none|reads_database|writes_database|calls_model|sends_notification|waits_for_human`), `config_model`,
`output_model`, `example`. `StepContext` is declared here as a protocol only (`ctx.db`, `ctx.llm`, `ctx.side_effect`,
`ctx.run`, `ctx.log`); the engine implements it in SPEC-007. Nodes are registered in one registry keyed by
`(type, version)`; registering a duplicate raises at import time. Block `run` methods in this spec raise
`NotImplementedYet("SPEC-007")`.

**R4 The 11 node definitions** (config and output Pydantic models; exact constraints):

| Node | Config | Output fields |
| --- | --- | --- |
| `schedule` (trigger) | `cron` (valid 5-field cron, minimum interval 1 minute; validated with `croniter`, new dependency allowed), `timezone` (IANA name, default `UTC`) | `scheduled_for` (datetime) |
| `manual` (trigger) | `input_schema` (optional JSON Schema, must itself be a valid Draft 2020-12 schema, max 20 KB) | `input` (object) |
| `db_read` | `sql` (non-empty, <= 20,000 chars), `params` (map name → literal or path), `max_rows` (1-10,000, default 500), `timeout_s` (1-120, default 30) | `rows` (list of objects), `row_count` (int), `truncated` (bool) |
| `db_write` | `sql` (non-empty), `params`, `expected_max_rows` (1-10,000, optional), `approval` (`auto` \| `always` \| `auto_if_rows_under:<N>` with N 1-10,000; default `always`) | `affected_rows` (int), `undo_ref` (string or null) |
| `transform` | `operations` (1-20 items, each a discriminated union: `select{fields}`, `rename{map}`, `filter{expr}`, `map{fields: {name: expr}}`, `count{}`, `sum{field}`, `group_by{keys, aggregates}`), `source` (path to a list) | `result` (any) |
| `ai_step` | `task` (1-4,000 chars), `tier` (`small`\|`mid`\|`top`, default `small`), `inputs` (map name → path), `output_schema` (JSON Schema, optional; default `{"type":"object","properties":{"text":{"type":"string"}}}`), `max_output_tokens` (1-4,096, default 512) | `output` (object matching the schema), `usage` (tokens, usd) |
| `decide` | `input` (path), `questions` (1-10; each: `id`, `prompt`, `kind` `choice`\|`score`\|`boolean`, `choices` required for `choice` with 2-10 unique values) | `decisions` (map question id → `{choice, score, probability}`) |
| `condition` | `expr` (see R5; must evaluate to boolean) | branch taken (`"true"`/`"false"`) |
| `for_each` | `items` (path to a list), `max_items` (1-1,000, default 100) | per iteration `item`, `index`; after the loop `results` (list of per-item outputs) |
| `approval` | `message` (template, 1-1,000 chars), `timeout` (`^\d+[smhd]$`, 1 minute to 30 days, default `7d`), `on_timeout` (`reject` \| `expire`, default `reject`) | `decision` (`approved`\|`rejected`\|`expired`), `decided_by`, `reason` |
| `notify` | discriminated on `channel`: `in_app{title, message}`; `email{to (1-20 valid emails), title, message}`; `webhook{channel_id (nch_...), title, message}` | `delivery_status` (`sent`\|`queued`\|`failed`), `notification_id` |

`db_read` and `db_write` SQL is checked by an injectable `SqlChecker` protocol (default: parses with `sqlglot`
and verifies statement kind: `SELECT` for reads; `UPDATE` or `INSERT` for writes, `DELETE`/DDL rejected). SPEC-007
and SPEC-011 plug in the DB gateway validator with `allowed_tables`; this spec must not import it.

**R5 Expression language (decides ADR-004).** A small, safe, statically analyzable grammar parsed by a
hand-written parser in `core/workflows/expressions.py`; **no `eval`, no third-party evaluator**.
```
expr     := or
or       := and ("or" and)*
and      := not ("and" not)*
not      := "not" not | cmp
cmp      := sum (("==" | "!=" | "<" | "<=" | ">" | ">=" | "in" | "not" "in") sum)?
sum      := term (("+" | "-") term)*
term     := unary (("*" | "/" | "%") unary)*
unary    := "-" unary | primary
primary  := NUMBER | STRING | "true" | "false" | "null" | list | call | path | "(" expr ")"
list     := "[" (expr ("," expr)*)? "]"
call     := IDENT "(" (expr ("," expr)*)? ")"
path     := IDENT ("." IDENT | "[" INT "]")*
```
Strings use single or double quotes. Functions (closed set): `len`, `is_null`, `contains`, `lower`, `upper`,
`coalesce`, `abs`. Semantics: strict typing (comparing incompatible types is an error, not false); `==`/`!=` with
`null` is allowed; `and`/`or` short-circuit; division by zero is an error; strings concatenate with `+`. Limits:
expression length <= 500, AST depth <= 20, evaluation step cap 1,000. Provide `parse(text) -> Ast`,
`check(ast, scope) -> list[Issue]` (static: unknown function, wrong arity, unresolved path, obvious type errors) and
`evaluate(ast, context) -> Value`. Evaluation raises typed errors (`ExpressionError`, `PathNotFound`,
`ExpressionTypeError`).

**R6 Templates and paths.**
- Text fields (`notify.message`, `notify.title`, `approval.message`, `ai_step.task`) support `{{ path }}`
  substitution only (no expressions or logic); `\{{` escapes. `null` renders as an empty string; a missing path is
  an error at run time and a validation error when statically provable.
- A **path** is `node_id.field...` with `[n]` indexing, or `trigger.<field>`, or `<for_each_id>.item` and
  `<for_each_id>.index` inside that loop's body only. Fields typed `Path` in a node's config model
  (`for_each.items`, `transform.source`, `decide.input`, every value of `ai_step.inputs`) accept only a path
  string. In `params` maps (`db_read`, `db_write`) a value is either a **literal** (any plain JSON value, including
  strings) or a **reference** written as an object `{"path": "each.item.order_id"}`; this removes any ambiguity
  between a literal string and a path. Update the example in `docs/workflow/schema.md` to this form.
- **Static scope analysis:** a path may only reference `trigger`, nodes that are ancestors of the referencing
  node in the tree, and (inside a loop body) the loop's `item`/`index`. The first segment after a node id must be
  a declared output field; deeper segments into `rows`, `result` or `output` are `any` and are not checked.

**R7 Validator** (`core/workflows/validate.py`): `validate(definition, *, sql_checker=None) -> ValidationReport`
with `valid`, `errors`, `warnings`. Each issue: `path` (JSON pointer), `code`, `message`. Codes include
`schema_error`, `unknown_node_type`, `unsupported_version`, `duplicate_node_id`, `unknown_edge_target`,
`multiple_start_nodes`, `no_start_node`, `unreachable_node`, `cycle`, `too_many_incoming_edges`,
`invalid_edge_condition`, `missing_branch`, `bad_expression`, `unresolved_path`, `scope_violation`,
`sql_rejected`, `invalid_cron`, `invalid_timezone`, `limit_exceeded`. Warnings: `db_write_without_approval`
(a `db_write` with `approval: auto`), `for_each_max_items_high` (> 500), `no_notify`. Validation collects **all**
issues (not just the first) and is deterministic.

**R8 Versions and migrations.** `schema_version` and per-node `version` are checked; unsupported versions give
`unsupported_version`. `core/workflows/migrations/` holds `migrate(definition) -> definition` from any older
`schema_version` to the latest; v1 contains the framework and a test-only fixture proving a 0→1 migration.

**R9 JSON Schema generation.** `make schemas` writes `docs/workflow/workflow.schema.json` (the workflow model plus
each node's config schema via `$defs`) from the Pydantic models. A new docs-check (the tenth) fails if the committed
file differs from a fresh generation.

**R10 API** (under `require_admin`): `GET /v1/nodes` → `[{type, kind, version, category, display_name, description,
side_effects, config_schema, output_schema, example}]`; `POST /v1/workflows/validate` `{definition}` → `200
{valid, errors, warnings}` (a malformed request body is `400 validation_failed`; an invalid *workflow* is still `200`
with `valid: false`).

**R11 Node docs, generated tables.** `make docs-nodes` (`tools/docs_gen/nodes.py`) writes or refreshes
`docs/workflow/nodes/<type>.md` for all 11 nodes: the Config and Outputs tables are generated between
`<!-- generated:config -->` / `<!-- /generated -->` markers from the models; everything else (purpose, behavior,
errors, cost, example) is hand-written following `docs/workflow/nodes/_template.md`. The node-coverage docs-check
(SPEC-001, check 6) additionally verifies the generated tables are current and the hand-written sections are
non-empty.

**R12 Fixtures.** `tests/fixtures/workflows/valid/` (at least 8 workflows including the one in
`docs/workflow/schema.md`, a loop with a condition inside, a manual trigger with an input schema, a workflow with
every node type) and `tests/fixtures/workflows/invalid/` (at least 30, each with its expected error code and JSON
pointer in a sidecar file).

## Contracts
- **API:** `GET /v1/nodes`, `POST /v1/workflows/validate` → `docs/api/endpoints/workflows.md`.
- **Data:** none.
- **Interfaces:** `Block`, `NodeSpec`, `StepContext` (protocol), `SqlChecker`, expression API, `validate`.

## Acceptance criteria
1. **Given** the example in `docs/workflow/schema.md`, **then** it validates with no errors (update that doc so the
   example matches the final format, including the top-level trigger).
2. **Given** each file in `invalid/`, **then** the report contains exactly the expected code at the expected JSON
   pointer; collecting all issues works (a fixture with 3 problems reports all 3).
3. **Given** graph mistakes (two start nodes, a cycle, an unreachable node, a node with two incoming edges, a
   `condition` with a third edge, a `for_each` without an `each` edge), **then** each is reported with its specific code.
4. **Given** the expression corpus (at least 60 valid and 40 invalid expressions), **then** parse, static check and
   evaluation give the expected value or error type; operator precedence, short-circuiting and null handling match R5.
5. **Given** adversarial expressions (`__import__`, attribute access on builtins, very long input, deep nesting,
   `1/0`, huge repetition), **then** they are rejected or fail safely within the limits and never execute host code.
6. **Given** a path to a node that is not an ancestor, a field not in the node's output, or `x.item` outside its loop,
   **then** `unresolved_path` or `scope_violation` is reported; a path into `rows[0].anything` is accepted.
7. **Given** templates, **then** `{{ path }}` substitutes, `\{{` escapes, `null` renders empty, and an expression
   inside `{{ }}` is rejected.
8. **Given** `db_write` with `DELETE` or DDL, or `db_read` with an `UPDATE`, **then** `sql_rejected`; with a plugged-in
   `SqlChecker` that returns an error, the error surfaces with its code.
9. **Given** `approval: "auto_if_rows_under:0"` or `"sometimes"`, **then** `schema_error`; `auto` produces the
   `db_write_without_approval` warning.
10. **Given** a cron below one-minute granularity, an unknown timezone or an invalid input schema, **then** the
    specific error code is reported.
11. **Given** `GET /v1/nodes`, **then** it returns 11 entries (2 triggers, 9 blocks), each with config and output JSON
    Schemas that validate their own `example`.
12. **Given** `make schemas`, **then** `workflow.schema.json` is written, validates every `valid/` fixture and rejects
    structural problems; a stale committed file fails `docs-check`.
13. **Given** `make docs-nodes`, **then** 11 node docs exist with current generated tables; editing a config model without
    regenerating fails `docs-check`.
14. **Given** a workflow over the limits (51 nodes, 257 KB, a 501-character expression), **then** `limit_exceeded`.
15. **Given** the migration fixture, **then** an old-version definition migrates to the latest and validates.
16. **Given** a scan of the repo, **then** `core/workflows` does not import `core/db_gateway` or `core/llm_gateway`.
17. **Given** a clean checkout, **then** `make check` passes and the PR cites SPEC-006.

## Out of scope
Executing nodes (SPEC-007), the visual editor (SPEC-011), parallel branches and merges, sub-workflows, loops other than
`for_each`, `http_request`, `wait`, `switch` and other v2 nodes, importing workflows from other tools.

## Test plan
Unit: models, graph rules, expression parser/checker/evaluator (corpus plus Hypothesis fuzzing for crashes and limit
adherence), templates, scope analysis, validator against fixtures, migrations, JSON Schema generation. Integration:
API endpoints with the test client.

## Docs to update
`docs/workflow/schema.md` (top-level trigger, tree shape and in-degree rule, expression grammar, final examples),
`docs/workflow/nodes/<type>.md` (11 files), `docs/workflow/workflow.schema.json` (generated),
`docs/api/endpoints/workflows.md` (new), `docs/adr/ADR-004-expression-language.md` (new: custom safe grammar chosen over
JSONPath+CEL, with reasons), `docs/adr/README.md` (move ADR-004 to accepted), `docs/specs/BACKLOG.md` (update the 007
entry to say it consumes this registry), `CLAUDE.md` (add `make schemas` and `make docs-nodes`), this spec
(`implemented`, links).

## Open questions
None.

## Implemented
- **R1 Workflow model:** `core/workflows/schema.py` (`WorkflowDefinition`, `NodeEntry`, `EdgeEntry`,
  `TriggerEntry`, `BudgetEntry`). Named `schema.py`, not `models.py` as the spec text says literally:
  `core/workflows/models.py` already holds the SQLAlchemy ORM model for the platform `workflows`
  table (SPEC-002); reusing that filename for the unrelated JSON-definition Pydantic models would
  collide with/shadow it. This is a deliberate, noted deviation from the spec's literal file path,
  not from its behavior (tests: `tests/unit/workflows/test_validate_fixtures.py`).
- **R2 Graph shape rules:** enforced in `core/workflows/validate.py` (`validate`): single start
  node, reachability, cycles (including self-loops), in-degree limit, per-node-kind edge/`when`
  rules (tests: `tests/unit/workflows/test_validate_fixtures.py`, fixtures in
  `tests/fixtures/workflows/invalid/`).
- **R3 Node registry and interface:** `core/blocks/base.py` (`Block`, `NodeSpec`, `StepContext`,
  `SqlChecker`, `NotImplementedYet`), `core/blocks/registry.py` (`NODE_REGISTRY`, `register_node`,
  `get_node`, `list_nodes`, `DuplicateNodeType`) (tests: `tests/unit/blocks/test_registry.py`).
- **R4 The 11 node definitions:** `core/blocks/{db_read,db_write,transform,ai_step,decide,condition,
  for_each,approval,notify}.py`, `core/triggers/{schedule,manual}.py`; default `SqlChecker` in
  `core/workflows/validate.py` (`DefaultSqlChecker`, `sqlglot`-based) (tests:
  `tests/unit/blocks/test_registry.py`, `tests/unit/workflows/test_validate_fixtures.py`).
- **R5 Expression language (ADR-004):** `core/workflows/expressions.py` (tokenizer, recursive-descent
  parser, `Ast`, `check`, `evaluate`); AST-depth (not grammar-depth) limiting so long chains ("huge
  repetition") and real nesting are both caught; a parenthesis-count budget as a parser-recursion
  guard (tests: `tests/unit/workflows/test_expressions.py`, including the adversarial corpus and
  Hypothesis fuzzing).
- **R6 Templates and paths:** `core/workflows/templates.py` (`render`, `extract_paths`); scope
  analysis in `core/workflows/validate.py` (`build_scope`, using `core/blocks/types.py`'s
  `PathStr`/`is_path_ref`) (tests: `tests/unit/workflows/test_templates.py`,
  `tests/unit/workflows/test_validate_fixtures.py`).
- **R7 Validator:** `core/workflows/validate.py` (`validate`, `ValidationReport`, `Issue`). `validate`
  is `async` (not specified explicitly, but consistent with "all interfaces are async" and with
  `SqlChecker.check` being async) (tests: `tests/unit/workflows/test_validate_fixtures.py`, 9 valid +
  36 invalid fixtures in `tests/fixtures/workflows/`).
- **R8 Versions and migrations:** `core/workflows/migrations/` (`framework.py`, `fixture_v0_to_v1.py`)
  (tests: `tests/unit/workflows/test_migrations.py`).
- **R9 JSON Schema generation:** `tools/docs_gen/schema.py` (`make schemas`); freshness checked by
  `tools/docs_check/workflow_schema_freshness.py` (checker 10), wired into
  `tools/docs_check/cli.py`. Per-node schemas are embedded under `$defs` as self-contained
  resources (their own `$id`) rather than a fully conditional (`if`/`then`) top-level schema: no
  JSON-Schema-validator dependency was available to test a full conditional schema, and deep
  per-node-type structural validation is `validate()`'s job (tested directly), not this generated
  file's.
- **R10 API:** `GET /v1/nodes`, `POST /v1/workflows/validate` in `apps/api/routes/workflows.py`,
  wired into `apps/api/app.py`. `require_admin` is not applied: that dependency is SPEC-003's (auth),
  built in parallel and not merged at the time this spec was implemented; the routes are open for now
  (tests: `tests/unit/api/test_workflows_routes.py`).
- **R11 Node docs, generated tables:** `tools/docs_gen/nodes.py` (`make docs-nodes`);
  `docs/workflow/nodes/<type>.md` for all 11 nodes; coverage/freshness extended in
  `tools/docs_check/node_provider_coverage.py` (`check_node_docs_current`).
- **R12 Fixtures:** `tests/fixtures/workflows/valid/` (9 workflows) and
  `tests/fixtures/workflows/invalid/` (36 fixtures, each with a `.expected.json` sidecar).
- **Docs:** `docs/workflow/schema.md` (top-level trigger, tree-shape/in-degree rule, expression
  grammar, final params/path example), `docs/workflow/nodes/*.md` (11), `docs/api/endpoints/workflows.md`
  (new), `docs/adr/ADR-004-expression-language.md` (new, accepted), `docs/adr/README.md` (ADR-004
  moved to accepted), `docs/specs/BACKLOG.md` (006 `implemented`; 007 entry notes it consumes this
  registry), `CLAUDE.md` (`make schemas`/`make docs-nodes`), `pyproject.toml` (new import-linter
  contract for AC16; `croniter`, `hypothesis` and `sqlglot` dependencies; a `croniter` mypy override).
- **Dependencies denied by the permission system (not added):** `jsonschema` (would have given a
  full Draft 2020-12 meta-schema validator for `manual.input_schema`/`ai_step.output_schema`;
  replaced with a structural check in `core/blocks/jsonschema_lite.py`) and `email-validator`
  (`pydantic[email]`'s `EmailStr`; replaced with a plain regex pattern in `core/blocks/notify.py`).
  Both are noted at their call sites.
