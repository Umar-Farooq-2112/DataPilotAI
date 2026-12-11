---
status: implemented
owner: core/channels/mcp
last_reviewed: 2026-12-11
purpose: MCP write tools that run several INSERT/UPDATE/DELETE statements in sequence, pass a generated key from one statement to the next, and carry code-computed effect flags instead of hard limits.
---
# SPEC-022: Multi-statement write tools, DELETE support, effect flags

**Status:** implemented (2026-12-11)
**Depends on:** SPEC-013 (MCP channel), SPEC-017 (prompt-driven MCP tools), SPEC-009 (policy,
approvals, undo), SPEC-007 (durable engine), SPEC-005 (connections, schema snapshot), SPEC-001
(seeded database roles)
**Modules touched:** `core/channels/mcp/` (`tool_spec.py`, `execute.py`, `synthesize.py`, its
prompt files, one new shared validation helper), `core/blocks/mcp_write.py`, `core/blocks/base.py`
+ `core/engine/dbcontext.py` (one new `ctx.db` method), `core/db_gateway/validator.py` (DELETE),
`core/connectors/base.py` + `core/connectors/postgres/` (`introspect` FK on-delete rule,
`connector.py`/`writes.py` DELETE preview/apply and the INSERT conflict fingerprint),
`core/policy/rules.py` (row cap becomes optional), `core/undo/service.py`, `core/common/settings.py`,
`tools/seed/roles.sql`, `apps/api/routes/mcp_endpoints.py`, `apps/mcp/dispatch.py`, `apps/web`
(MCP endpoint detail page, create/draft wizard, test-call panel),
`apps/api/routes/runs.py`, `apps/api/routes/approvals.py`, `apps/api/routes/undo.py`,
`apps/api/deps.py`, `apps/web/src/lib/nav.ts`,
`core/policy/rule_checks.py`

## Goal
Real tasks need more than one write ("create an order, then its line items"; "delete a customer's
cart lines, then the cart"). Today an MCP write tool is exactly one `UPDATE` or `INSERT`. This spec
lets one tool run any number of single-table `INSERT`/`UPDATE`/`DELETE` statements in order, lets a
later statement use the key of a row an earlier one wrote, and replaces hard platform limits with
effect flags the system computes for every tool, so a person sees exactly what a tool can do
(delete, touch many rows, span tables, cascade) when they add it. Safety comes from the tool
being correct, scoped and visible, not from blocking features.

## Decisions (owner, 2026-12-11)
- **Execution model:** chain one `mcp_write` durable step per statement in one run (reuses every
  existing check one statement at a time). Not atomic: a failed statement leaves earlier ones
  applied; they are undone per step. Rejected: one database transaction for all statements (new
  connector primitive and undo redesign); exposing user workflows as tools (more indirection).
- **Value passing:** a later statement may use a primary-key value of the single row an earlier
  statement wrote (needed for parent-then-child inserts with database-generated keys).
- **DELETE is supported**, including deletes that cascade through foreign keys.
- **No forced approval and no forced limits.** Approval is the tool owner's per-tool choice, with a
  new `auto` policy. The platform-wide MCP write row cap becomes an optional setting, off by
  default. The number of statements per tool is a setting with a high default.
- **No cascade capture.** Rows the database changes through `ON DELETE CASCADE`/`SET NULL`/
  `SET DEFAULT` are not captured for undo (too complex); instead the tool is flagged so this is
  visible before it is ever used.
- **Effect flags on every write tool**, computed by code from the validated SQL and the schema
  snapshot, never taken from the LLM: statement kinds, tables written, multi-row, multi-statement,
  tables a delete may cascade into, and whether undo is full or partial.
- **The three pre-build review fixes** (R11-R13 below) are in scope.

## Behavior
1. A write tool has either `sql` (one statement, exactly as today) or `steps` (two or more). Each
   step is `{sql, refs}`; `refs` maps a placeholder in that step to `{step, column}` ("fill
   `:order_id` with the `order_id` primary-key value of the row step 1 wrote").
2. On creation (hand-written via the API or drafted by the LLM) every statement is validated with
   the real validator, references are checked against the steps' real tables and primary keys, and
   the tool's effect flags are computed and stored. A tool failing any check is never saved.
3. The person adding tools to an endpoint sees each tool's statements and its effect flags (for
   example "deletes; many rows; 2 tables; may cascade into order_lines; undo partial") before
   saving. Tools that delete need their own explicit acknowledgement, like write tools today.
4. On a call, the platform starts one durable run with one `mcp_write` node per statement, chained
   in order. Each statement only receives the caller arguments it uses, plus resolved references.
5. Each statement gets its own policy decision under the tool's `write_policy`: `auto` applies
   without approval; `always` asks a human for each statement, in order (statement k's preview
   depends on statement k-1's effect); `auto_if_rows_under:N` asks only above N rows.
6. A statement referencing an earlier one requires that statement to have written exactly one
   row; otherwise it fails closed before writing anything.
7. The first statement that is blocked, rejected or fails ends the run. Earlier statements stay
   applied; the result says which statement stopped it and that earlier ones were not rolled back,
   with the `run_id` for undo.
8. Undo stays per step and restores updated, inserted and deleted rows the step wrote itself;
   rows changed by a cascade are not restored (the tool's `undo: partial` flag said so).

## Requirements
- **R1 (tool shape).** `ToolSpec` gains `steps: tuple[WriteStep, ...]` (default empty) and
  `effects: ToolEffects | None` (write tools only). `WriteStep = {sql: str (non-empty),
  refs: dict[str, StepRef]}`, `StepRef = {step: int >= 1, column: str}`. A tool has exactly one of
  a non-empty `sql` or a non-empty `steps`; `steps` only when `kind == "write"`, with between 2 and
  `MCP_MAX_WRITE_STEPS` entries (setting, default 20; one statement always uses plain `sql`).
  `tables` is the union of every statement's tables. All steps share the tool's `write_policy` and
  `params_schema`. A stored endpoint scope without `steps`/`effects` loads exactly as before
  (`effects` is recomputed when such a tool is next saved).
- **R2 (creation-time validation, one shared path).** One function validates a write tool's
  statements and computes its effects, used by both `apps/api/routes/mcp_endpoints.py`'s
  `_validate_and_build_tool` and `core/channels/mcp/synthesize.py`'s `_validate_candidate` (never
  two copies). Per statement: `validate_write` with that statement's own params (its
  `params_schema` properties used in its SQL, plus its `refs` names). Reject: a ref whose `step` is
  not strictly earlier; a ref `column` that is not a primary-key column of the referenced
  statement's target table; a ref name that is also a `params_schema` property; a placeholder that
  is neither a property nor a ref; a `params_schema` property no statement uses. Messages name the
  statement number.
- **R3 (DELETE).** `validate_write` accepts a single-table `DELETE` with a `WHERE` clause (same
  rule as `UPDATE`'s existing `unbounded_update`), same table-scope, function and parameter
  checks. Preview shows the rows that would be deleted; apply deletes them with the existing
  exactly-once/conflict path (primary-key-set fingerprint, like `UPDATE`); the undo log records
  each deleted row's full `before` image with `after = null`; undo re-inserts it (a row with that
  key existing again is a `conflict`, never overwritten).
- **R4 (effect flags, computed in code).** `ToolEffects = {kinds: list["insert"|"update"|"delete"],
  tables_written: list[str], multi_statement: bool, multi_row: bool, cascades_to: list[str],
  undo: "full"|"partial"}`. `multi_row` is false only when every `UPDATE`/`DELETE` statement's
  `WHERE` pins every primary-key column with `=` to a parameter or ref (AND-combined) and every
  `INSERT` is a single-row `VALUES`. `cascades_to` lists every table reachable from a `DELETE`
  statement's target through foreign keys whose on-delete rule is `CASCADE`, `SET NULL` or
  `SET DEFAULT` (recursively). `undo` is `partial` when `cascades_to` is non-empty, else `full`.
  This needs the schema snapshot's `ForeignKeySnapshot` to carry `on_delete` (from
  `pg_constraint.confdeltype`; an older snapshot without it is treated as unknown, which marks a
  deleting tool `undo: partial` - fail closed toward disclosure). Effects appear in `ToolOut`, in
  the UI next to each tool, and as a one-line suffix on the MCP tool's description so calling
  agents see them too.
- **R5 (execution).** `start_write_tool` builds one `mcp_write` node per statement (ids `write_1`
  ... `write_N`, chained by edges); a single-statement tool keeps its single node `write`. Each
  node's `config.params` holds only the caller arguments that statement uses; `config.param_refs`
  maps each ref placeholder to `{"node": "write_<j>", "column": <col>}`. Idempotency key unchanged.
- **R6 (value passing, fail closed).** `McpWriteConfig` gains `param_refs` (default empty). Before
  proposing its write the block resolves each ref from the referenced node's output in its
  ancestor inputs: that output's `written_keys` must hold exactly one row containing `column`,
  otherwise `PolicyBlocked(code="ambiguous_step_reference")` and nothing is written. Resolved
  values are merged into the params before `propose_write`, so they are validated, previewed,
  approved and fingerprinted like caller arguments.
- **R7 (written keys).** `McpWriteOutput` gains `written_keys: list[dict[str, Any]]`: primary-key
  values of every row the step wrote, read from that step's `undo_log` entries through a new
  `ctx.db.written_keys()`, so it is right even after `reconcile_write` recovered a write following
  a crash (whose result has `affected_rows: None`; the step then reports `len(written_keys)`).
- **R8 (approval and limits are the owner's choice).** `write_policy` accepts `auto` (no approval)
  in addition to `always` and `auto_if_rows_under:N`; `N`'s upper bound of 10 is removed (any
  positive integer). MCP writes also do not get SPEC-009's platform `RowLimit` rule (approve above `WRITE_ROW_LIMIT_APPROVE`, block above `WRITE_ROW_LIMIT_BLOCK`); `DEFAULT_RULES` for agent workflows keep it. `McpWritePolicy`'s cap at `WRITE_ROW_LIMIT_APPROVE` becomes optional: it
  applies only when the new setting `MCP_WRITE_ROW_LIMIT` is set (unset by default = no cap).
  Endpoint creation with any deleting tool requires `acknowledge_delete_tools: true` (alongside the
  existing `acknowledge_write_tools`).
- **R9 (results).** For a multi-statement tool the result (`WriteToolResult`, `ToolCallOutcome`,
  `get_write_status`, API `test-call`, MCP tools/call) adds `steps: [{index, node_id, status,
  affected_rows}]` and reports `affected_rows` as the total over applied statements.
  `pending_approval` says "statement k of N awaits approval"; a stopped run says which statement
  stopped it and that statements 1..k-1 were applied and not rolled back. Single-statement results
  are unchanged.
- **R10 (LLM drafting).** The synthesis response schema lets a write candidate carry `steps`
  (JSON-encoded string, like `params_schema`, to stay within strict structured output). A new
  prompt version tells the model: use several statements when the task needs them; pass generated
  keys with `refs`; draft a `DELETE` only when the request asks for deletion and prefer a soft
  delete (a status/`deleted_at` update) when the table has such a column; always target rows by a
  caller-supplied key unless the request is explicitly about many rows. Previous prompt files stay.
  The model never sets effects; R4 computes them.
- **R11 (INSERT conflict fingerprint).** For `statement_kind == "insert"` only, the preview/apply
  conflict fingerprint is computed over the values of the columns the statement itself names (its
  explicit column list; all columns if none), not over the returned primary keys - because the
  preview's rolled-back `INSERT` consumes a sequence value, so today every `INSERT` into a table
  with a database-generated key conflicts forever. `UPDATE`/`DELETE` keep the primary-key-set
  fingerprint. The approval preview labels a database-generated key "assigned when applied".
  For `INSERT ... VALUES`, a named column whose value is computed at run time in any row
  (`DEFAULT`, `now()`, `gen_random_uuid()`, any expression other than a placeholder or a literal) is
  left out of the fingerprint; unquoted column names are lower-cased as Postgres folds them.
- **R12 (seeded write role).** `tools/seed/roles.sql`'s `dp_writer` gets `DELETE` on tables and
  `USAGE` on sequences (plus default privileges for future ones), so inserts with sequence defaults,
  delete tools, and undo of inserts all work on seeded databases. The connection test's
  `no_delete_truncate_create` warning stops saying DELETE is "blocked anyway" (TRUNCATE/CREATE
  remain blocked). SPEC-001's role description is updated.
- **R13 (out-of-order undo fails safely).** A foreign-key violation raised by an undo statement
  (for example undoing a parent insert while a later step's child row still references it) rolls
  back that statement and records the entry as `conflict` with "still referenced by other rows -
  undo the later steps first", instead of the undo API failing with a 500 mid-batch. Undo is also
  refused (409 `undo_order`) while a later step of the same run still has un-undone writes, which
  covers cascading foreign keys that would otherwise silently remove later steps' rows (known
  limitation: a later step whose undo ended as `conflict` does not block).
- **R14 (existing guardrails unchanged).** Parameter binding, table scope, forbidden statements
  (DDL, `TRUNCATE`, data-modifying CTEs), confirmed-rule checks, preview/conflict re-check,
  exactly-once apply and undo logging apply to every statement. `INSERT ... ON CONFLICT` and an
  `UPDATE` that assigns a primary-key column are rejected (`forbidden_statement`): undo could not
  restore the row they overwrite, and would delete a row that existed before the write.

## Contracts
- **API:** `POST /v1/mcp-endpoints`, `PATCH /v1/mcp-endpoints/{id}`, `POST /v1/mcp-endpoints/
  draft-tools`, `POST /v1/mcp-endpoints/{id}/test-call`. `ToolIn` gains `steps` (default empty);
  its `sql` becomes optional (default `""`), so callers sending only `sql` behave as before.
  `ToolOut` gains `steps` and `effects`. Create/patch gain `acknowledge_delete_tools`. Test-call
  response gains `steps`. `write_policy` gains `auto`. See `docs/api/endpoints/mcp.md`.
- **Data:** no migration. `steps`/`effects` live in `channel_endpoints.scope` JSON;
  `written_keys` in `steps.output` JSON; `on_delete` in the schema snapshot JSON.
- **Settings:** `MCP_MAX_WRITE_STEPS` (default 20), `MCP_WRITE_ROW_LIMIT` (optional, unset = no
  cap).
- **Interfaces, nodes, events:** `ToolSpec.steps`, `ToolSpec.effects`, `WriteStep`, `StepRef`,
  `ToolEffects`; `ForeignKeySnapshot.on_delete`; `McpWriteConfig.param_refs`;
  `McpWriteOutput.written_keys`; `StepContext.db.written_keys() -> list[dict]`; statement kind
  `delete` in `ValidatedWriteSQL`; error code `ambiguous_step_reference`.

## Acceptance criteria
1. Invalid multi-statement tools are rejected (API and synthesis paths) with the statement number:
   `steps` on a read tool, 1 step, more than `MCP_MAX_WRITE_STEPS`, a ref to the same or a later
   step, a ref column that is not a primary key of the referenced table, an unresolved
   placeholder, an unused property, a ref name equal to a property.
2. Existing single-statement read and write tools, including ones already stored in an endpoint
   scope, behave exactly as before (node id `write`, same result shape).
3. A 2-statement tool "insert parent; insert child with `parent_id` ref" under `auto` applies both;
   the child's foreign key equals the parent's database-generated key; result `affected_rows: 2`
   with two applied steps.
4. A tool whose statement 2 is blocked leaves statement 1 applied; the result is `blocked`, names
   statement 2 and says statement 1 was applied and not rolled back.
5. A ref to a statement that wrote 0 or 2 rows fails with `ambiguous_step_reference`, writing
   nothing.
6. Under `always`, the call returns `pending_approval` for statement 1; after approval the run
   pauses again for statement 2; after that approval both are applied.
7. Undoing statement 2 then statement 1 restores the database; undoing statement 1 first records a
   `conflict` with the "undo the later steps first" detail and no 500 (R13).
8. A `DELETE` statement deletes the targeted rows; its undo re-inserts them; a `DELETE` without
   `WHERE` is rejected at creation.
9. Effects are computed correctly: a delete-by-primary-key tool is `multi_row: false`; a delete by
   a non-key column is `multi_row: true`; deleting from a table referenced by an
   `ON DELETE CASCADE` foreign key lists that child in `cascades_to` and is `undo: partial`;
   effects never come from the LLM's output.
10. An `INSERT` into a table with a sequence-generated key applies under `auto` (no endless
    conflict) and under `always` after exactly one approval (R11); an `INSERT ... SELECT` whose
    source rows changed between preview and apply still conflicts.
11. With no `MCP_WRITE_ROW_LIMIT` set, a write affecting more than 1,000 rows under `auto` is
    applied; with it set, a larger write is blocked.
12. A fake-LLM draft with a valid multi-statement candidate becomes a `ToolSpec` with `steps` and
    effects; one with an invalid ref lands in `failed` with the R2 message.
13. A write recovered by `reconcile_write` after a simulated crash reports correct `written_keys`
    and `affected_rows`.
14. A seeded `dp_writer` can insert into a table with a `serial` key and delete rows (R12).
15. **End to end, live:** on the running docker-compose stack, against a real Postgres database
    whose write login has the R12 grants, through the actual MCP Streamable HTTP endpoint
    (the MCP tools/call method): AC3, AC4, AC6, AC7, AC8 and a cascading delete (flagged `undo: partial`,
    cascaded rows really removed) hold, verified by querying the customer database directly.

## Out of scope
- Atomic all-or-nothing execution across statements.
- Capturing rows changed by `ON DELETE CASCADE`/`SET NULL`/`SET DEFAULT` or by customer triggers
  for undo (flagged `undo: partial` instead).
- One approval covering every statement of a call.
- References to non-primary-key columns or to multi-row statements (fail closed).
- One-click "undo the whole tool call" (undo stays per step, in reverse order).
- Multiple statements in read tools (a read tool can already join tables).
- `DELETE` without `WHERE` (rejected, like `UPDATE` without `WHERE` today).

## Test plan
- Unit: `ToolSpec`/`WriteStep`/`ToolEffects` validation; the shared validator (every AC1 case);
  effect computation (AC9) on synthetic snapshots; validator `DELETE` acceptance/rejection;
  INSERT fingerprint (AC10) in `writes.py`; `start_write_tool` run definition; `mcp_write` ref
  resolution with the existing fake `ctx`; result aggregation; synthesis with the fake LLM (AC12);
  `ToolIn`/`ToolOut` round trip; undo FK-violation handling.
- Integration (testcontainers Postgres): AC3-AC8, AC10, AC11, AC13, AC14 through the real engine and
  connector.
- Live end to end (AC15): the docker-compose stack plus a real database (the builder picks one of
  the stack's sample/practice databases or the study databases) with a parent/child pair whose
  parent key is database-generated and a child FK with `ON DELETE CASCADE`. Results and the exact
  commands go in this spec's "Implemented" section.

## Docs to update
- `docs/api/endpoints/mcp.md` (tool `steps`/`effects`, `write_policy: auto`,
  `acknowledge_delete_tools`, test-call/MCP tools/call `steps`, `ambiguous_step_reference`).
- `docs/workflow/nodes/mcp_write.md` (`make docs-nodes`).
- `docs/architecture/db-gateway.md` (DELETE in the write path, INSERT fingerprint).
- `docs/adr/ADR-020-sequential-multi-statement-write-tools.md` (new: sequential non-atomic
  execution, single-row primary-key value passing, effect flags instead of limits, no cascade
  capture).
- `docs/adr/ADR-021-insert-conflict-fingerprint.md` (new: why INSERTs fingerprint named-column
  values, not generated keys).
- `docs/specs/SPEC-001-*.md` (dp_writer grants), `SPEC-009` (DELETE in the write path, optional
  approval), `SPEC-013` (optional row cap, multi-statement tools), `SPEC-017` (multi-statement
  drafting) - one-line pointers to this spec where they state the old rule.
- `docs/specs/BACKLOG.md` (add this spec; add "atomic multi-statement writes" and "cascade capture
  for undo" as follow-ups).
- `docs/api/openapi.yaml` (`make openapi`) and the web client (`make client`).

## Open questions
None.

## Implemented
Date: 2026-12-11. Branch `spec-022-multi-statement-writes`, commits `6ecb1ef..e1a21f6` (plus the
commit adding the live check). Live-check fixes found by the first run: `687d8bf` (undo refuses with
409 `undo_order` while a later step has un-undone writes, covers `ON DELETE CASCADE`), `b42aa7d`
(runs and approvals reachable in `MCP_ONLY_MODE`), `e1a21f6` (blocked write results carry
`error_code`).

Commands run (docker-compose stack, `.env` unchanged, `MCP_ONLY_MODE=true`):
```
docker compose --env-file .env -f deploy/docker-compose.yml build api worker mcp web
docker compose --env-file .env -f deploy/docker-compose.yml up -d api worker mcp web
uv run python -m tools.e2e.spec022_live_check      # sets up e2e_* tables, re-applies roles.sql, cleans up
uv run ruff check tools/e2e
```
Live result (AC15), 9/9 PASS, verified by querying the customer database directly as admin:
- AC3, AC10: two-statement insert with a serial-key ref applies under `auto`, `affected_rows == 2`: PASS
- AC4: statement 2 fails (NOT NULL); parent kept, no child; result names statement 2 and "statements 1-1 were applied", `error_code` set: PASS
- AC6: `always` policy, one approval per statement via `POST /v1/approvals/{id}/decide`, `get_write_status`: PASS
- AC7: undo 2 then 1 restores; undo 1 first returns 409 `undo_order` for both a RESTRICT FK and an `ON DELETE CASCADE` FK (child row kept): PASS
- AC8: DELETE by primary key, undo re-inserts: PASS
- AC9 (effects): `cascades_to == ["public.e2e_child"]`, `undo: partial`: PASS
- Cascading delete removes parent and child: PASS

Code: `core/channels/mcp/write_tool.py`, `core/channels/mcp/execute.py`, `core/blocks/mcp_write.py`,
`core/channels/mcp/tool_spec.py`, `core/connectors/postgres/writes.py`, `core/db_gateway/validator.py`,
`core/undo/service.py`. Live check: `tools/e2e/spec022_live_check.py`.
Tests: `tests/unit/channels/mcp/test_write_tool.py`, `tests/unit/channels/mcp/test_execute_write.py`,
`tests/unit/api/test_mcp_endpoint_write_tools.py`, `tests/unit/db_gateway/test_validate_write.py`,
`tests/integration/test_undo_order.py`, `tests/integration/test_undo_entries.py`,
`tests/integration/test_postgres_connector.py`, `tests/integration/test_seed_roles.py`.
