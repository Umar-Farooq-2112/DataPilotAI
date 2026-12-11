---
status: draft
owner: core/channels/mcp
last_reviewed: 2026-12-11
purpose: Task-by-task implementation plan for SPEC-022 (multi-statement MCP write tools, DELETE, effect flags).
---
# SPEC-022 Multi-Statement Write Tools Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One MCP write tool can run any number of single-table INSERT/UPDATE/DELETE statements in order, pass a generated key from one statement to the next, and carry code-computed effect flags instead of forced limits.

**Architecture:** A multi-statement tool becomes one durable run with one `mcp_write` node per statement (`write_1 -> write_2 -> ...`), reusing the existing validate/preview/policy/approve/apply/undo path per statement. A later node reads the earlier node's `written_keys` output (from the undo log) to fill a reference. DELETE goes through the same write path; MCP writes get their own policy rule set with no forced row cap.

**Tech Stack:** Python 3.12 (uv), FastAPI, Pydantic v2, SQLAlchemy async, psycopg 3, sqlglot, pytest + testcontainers; Next.js + TypeScript (pnpm, vitest).

**Spec:** `docs/specs/SPEC-022-multi-statement-write-tools.md` (approved). Read it before any task.

## Global Constraints

- Every commit message references `SPEC-022` and ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `uv run ruff check apps core tests tools`, `uv run mypy apps core` (strict) and the relevant `uv run pytest` must pass before each commit.
- Tests are written first and seen failing (CLAUDE.md spec-first loop).
- Only `core/db_gateway` and `core/connectors` touch customer databases; blocks use `ctx.db`.
- Pydantic models for every config, API body and output; no untyped dicts between modules.
- No `TODO` without `SPEC-022` in it.
- Settings (exact names): `mcp_max_write_steps: int = 20` (`MCP_MAX_WRITE_STEPS`), `mcp_write_row_limit: int | None = None` (`MCP_WRITE_ROW_LIMIT`, unset = no cap).
- Error codes (exact strings): `unbounded_delete`, `invalid_step_reference`, `too_many_steps`, `ambiguous_step_reference`.
- `write_policy` values: `auto`, `always`, `auto_if_rows_under:N` with any `N >= 1`.
- Single-statement tools keep node id `write` and their current result shape.
- `DEFAULT_RULES` (agent `db_write`) behavior is unchanged; DELETE is only enabled on the MCP path (`allow_delete=True`).
- Docker deploy of changed Python code during live checks: `docker cp` into `deploy-api-1`, `deploy-worker-1`, `deploy-mcp-1`, then `docker compose --env-file .env -f deploy/docker-compose.yml restart api worker mcp`. The web container needs `docker compose ... build web && ... up -d web`.

## Review Focus

1. **Approval resume of an INSERT.** An approval stores the write as JSON (`dbcontext.py` around lines 305/383/453) and rebuilds `ValidatedWriteSQL` from it. If `insert_columns` isn't stored, a resumed INSERT falls back to primary-key hashing and conflicts forever. Task 2 adds the round-trip test.
2. **A ref to an earlier UPDATE/DELETE step.** `written_keys` must come from the undo log for every statement kind, not only INSERT. For DELETE it is the deleted rows' keys. Task 8 tests a ref to an UPDATE step.
3. **Undo partway through a batch.** The existing `InsufficientPrivilege` branch calls `conn.rollback()` on the whole customer transaction. That silently reverts rows already restored in the same batch, while the platform marks them `undone`. Task 3's per-entry savepoint fixes this and has its own test.
4. **Duplicate placeholder across statements.** The same caller argument (e.g. `:order_id`) is used by two statements. Each statement must get it, and the "unused property" check must not count it twice. Task 6 tests this.
5. **A stored scope from before this change.** An endpoint saved before this spec has no `steps`/`effects` and a `write_policy` like `auto_if_rows_under:5`. It must load, be listed by the MCP server and be callable. Task 6 (load) and Task 9 (call) test this.

---

## File Structure

| File | Change | Responsibility |
| --- | --- | --- |
| `core/connectors/base.py` | modify | `ValidatedWriteSQL`/`WritePreview` gain `"delete"`, `insert_columns`; `RowDiff.after` optional; `ForeignKeySnapshot.on_delete` |
| `core/db_gateway/validator.py` | modify | `validate_write(..., allow_delete=False)`, `UNBOUNDED_DELETE` |
| `core/connectors/postgres/writes.py` | modify | `write_fingerprint` (INSERT named-column fingerprint, R11) |
| `core/connectors/postgres/connector.py` | modify | DELETE preview/apply rows, fingerprint use |
| `core/connectors/postgres/introspection.py` | modify | read `confdeltype` into `on_delete` |
| `core/connectors/postgres/checks.py` | modify | DELETE warning text (R12) |
| `core/undo/service.py` | modify | `_undo_delete`, `_undo_entry` with per-entry savepoint, FK-violation conflict (R13) |
| `tools/seed/roles.sql` | modify | `dp_writer` DELETE + sequence USAGE (R12) |
| `core/policy/rules.py` | modify | `MCP_WRITE_RULES`, `SqlAllowList(allowed_kinds)`, optional `McpWritePolicy` cap |
| `core/engine/dbcontext.py` | modify | `propose_write`/`reevaluate_write` take `rules`, `allow_delete`; `written_keys()`; approval JSON carries `insert_columns` |
| `core/blocks/base.py` | modify | `written_keys` on the `ctx.db` protocol |
| `core/blocks/mcp_write.py` | modify | `param_refs`, `written_keys` output, `auto` policy, MCP rule set |
| `core/channels/mcp/tool_spec.py` | modify | `StepRef`, `WriteStep`, `ToolEffects`, `ToolSpec.steps/effects`, policy pattern |
| `core/channels/mcp/write_tool.py` | **create** | shared validation + effect computation for write tools (R2/R4) |
| `core/channels/mcp/execute.py` | modify | N-node run definition, per-step result aggregation (R5/R9) |
| `apps/mcp/dispatch.py` | modify | effects suffix in tool description; `steps` in structured result |
| `apps/api/routes/mcp_endpoints.py` | modify | `ToolIn.steps`, `ToolOut.steps/effects`, `acknowledge_delete_tools`, test-call `steps` |
| `core/channels/mcp/synthesize.py` + `prompts/synthesize_tools.v2.md`, `synthesize_tools_repair.v2.md` | modify/create | multi-statement drafting (R10) |
| `core/common/settings.py` | modify | the two settings |
| `apps/web/src/components/mcp/*`, `apps/web/app/(app)/approvals/[id]/page.tsx` | modify | statements, effects, delete acknowledgement, per-step results, deleted-row preview |
| `tools/e2e/spec022_live_check.py` | **create** | live end-to-end check (AC15) |
| docs (see Task 13) | modify/create | API, ADR-020/021, spec pointers, backlog |

---

### Task 1: Write-path types and DELETE in the validator

**Files:**
- Modify: `core/connectors/base.py` (`ValidatedWriteSQL` ~line 237, `RowDiff` ~275, `WritePreview` ~286)
- Modify: `core/db_gateway/validator.py` (`validate_write` ~491, `_parse_single_write_statement` ~556, `_write_shape` ~594)
- Test: `tests/unit/db_gateway/test_validate_write.py`

**Interfaces:**
- Produces: `ValidatedWriteSQL.statement_kind: Literal["update","insert","delete"]`; `ValidatedWriteSQL.insert_columns: tuple[str, ...] = ()` (the INSERT's explicit column list in order, empty when the statement has none or isn't an INSERT); `RowDiff.after: dict[str, Any] | None`; `WritePreview.statement_kind` same Literal; `validate_write(sql_text, *, writable_tables, readable_tables, params=None, allow_delete: bool = False) -> ValidatedWriteSQL`; constant `UNBOUNDED_DELETE = "unbounded_delete"`.

- [ ] **Step 1: Write the failing tests**

```python
WRITABLE = {"public.orders": ("id",), "public.order_lines": ("id",)}
READABLE = frozenset(WRITABLE)

def test_delete_with_where_is_accepted_when_allowed() -> None:
    v = validate_write("DELETE FROM public.orders WHERE id = :id", writable_tables=WRITABLE,
                       readable_tables=READABLE, params={"id": 1}, allow_delete=True)
    assert v.statement_kind == "delete"
    assert v.table == "public.orders"
    assert v.select_before_sql is not None and "WHERE" in v.select_before_sql

def test_delete_is_rejected_by_default() -> None:
    with pytest.raises(SqlRejected) as e:
        validate_write("DELETE FROM public.orders WHERE id = :id", writable_tables=WRITABLE,
                       readable_tables=READABLE, params={"id": 1})
    assert e.value.code == "forbidden_statement"

def test_delete_without_where_is_unbounded() -> None:
    with pytest.raises(SqlRejected) as e:
        validate_write("DELETE FROM public.orders", writable_tables=WRITABLE,
                       readable_tables=READABLE, params={}, allow_delete=True)
    assert e.value.code == "unbounded_delete"

def test_delete_using_other_table_must_be_readable() -> None:
    with pytest.raises(SqlRejected) as e:
        validate_write("DELETE FROM public.orders o USING public.secret s WHERE o.id = s.id",
                       writable_tables=WRITABLE, readable_tables=READABLE, params={},
                       allow_delete=True)
    assert e.value.code == "table_not_allowed"

def test_insert_records_its_explicit_column_list() -> None:
    v = validate_write("INSERT INTO public.order_lines (order_id, qty) VALUES (:o, :q)",
                       writable_tables=WRITABLE, readable_tables=READABLE, params={"o": 1, "q": 2})
    assert v.insert_columns == ("order_id", "qty")

def test_update_has_no_insert_columns() -> None:
    v = validate_write("UPDATE public.orders SET status = :s WHERE id = :id",
                       writable_tables=WRITABLE, readable_tables=READABLE,
                       params={"s": "x", "id": 1})
    assert v.insert_columns == ()
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/db_gateway/test_validate_write.py -v`
Expected: the six new tests FAIL (`allow_delete` unexpected keyword / no `insert_columns`).

- [ ] **Step 3: Implement**

In `_parse_single_write_statement`, accept `exp.Delete` only when `allow_delete` (pass it through); otherwise keep the existing `forbidden_statement` message. In `_write_shape`, return `"delete"` with the target table (unwrap an `exp.Alias`) and whether `where` is present. In `validate_write`, raise `UNBOUNDED_DELETE` ("DELETE must have a WHERE clause") when a delete has no WHERE. Build `select_before_sql` for delete exactly like UPDATE: `SELECT * FROM <target> <where>`. Read `insert_columns` from an `exp.Insert` whose `this` is an `exp.Schema` (its `expressions` identifiers, original case, in order). Update the module docstring to say UPDATE, INSERT or (when allowed) DELETE.

- [ ] **Step 4: Run the validator tests**

Run: `uv run pytest tests/unit/db_gateway -v`
Expected: PASS (all, including existing ones).

- [ ] **Step 5: Run mypy on the changed modules**

Run: `uv run mypy core/connectors/base.py core/db_gateway/validator.py`
Expected: `Success`. If `RowDiff.after` being optional breaks a caller, fix that caller with an explicit `None` branch (do not cast it away).

- [ ] **Step 6: Commit**

```bash
git add core/connectors/base.py core/db_gateway/validator.py tests/unit/db_gateway/test_validate_write.py
git commit -m "feat(SPEC-022): DELETE in validate_write behind allow_delete; record INSERT column list"
```

---

### Task 2: Connector DELETE preview/apply and the INSERT fingerprint (R3, R11)

**Files:**
- Modify: `core/connectors/postgres/writes.py`, `core/connectors/postgres/connector.py` (`_build_preview` ~338, `apply_write` ~266)
- Modify: `core/engine/dbcontext.py` (approval action JSON at ~305 and ~383; `validated_from_approval` ~453)
- Test: `tests/unit/connectors/test_postgres_writes.py`, `tests/integration/test_postgres_connector.py`, `tests/unit/engine/` (the existing dbcontext approval test file; add the round-trip test there)

**Interfaces:**
- Consumes: Task 1's `ValidatedWriteSQL.insert_columns`, `"delete"` kind.
- Produces: `write_fingerprint(sql: ValidatedWriteSQL, rows: Sequence[dict[str, Any]]) -> str` in `writes.py`. For `insert` it hashes, order-independently, each row's values for `sql.insert_columns` (all of the row's columns when empty); for `update`/`delete` it is `compute_key_set_hash` over primary keys. `WritePreview.key_set_hash` and `WriteResult.key_set_hash` keep their names and carry this value.

- [ ] **Step 1: Write the failing unit tests (`test_postgres_writes.py`)**

```python
def _ins(cols: tuple[str, ...]) -> ValidatedWriteSQL:
    return ValidatedWriteSQL(normalized_sql="INSERT ...", statement_kind="insert",
                             table="public.t", pk_columns=("id",), params={}, insert_columns=cols)

def test_insert_fingerprint_ignores_generated_key_and_defaults() -> None:
    a = write_fingerprint(_ins(("name",)), [{"id": 7, "name": "x", "created_at": "t1"}])
    b = write_fingerprint(_ins(("name",)), [{"id": 8, "name": "x", "created_at": "t2"}])
    assert a == b

def test_insert_fingerprint_changes_when_named_values_change() -> None:
    a = write_fingerprint(_ins(("name",)), [{"id": 7, "name": "x"}])
    b = write_fingerprint(_ins(("name",)), [{"id": 7, "name": "y"}])
    assert a != b

def test_update_and_delete_fingerprint_is_the_primary_key_set() -> None:
    v = ValidatedWriteSQL(normalized_sql="DELETE ...", statement_kind="delete",
                          table="public.t", pk_columns=("id",), params={})
    assert write_fingerprint(v, [{"id": 1, "x": 1}]) == compute_key_set_hash([{"id": 1}])
```

- [ ] **Step 2: Write the failing integration tests (`test_postgres_connector.py`, reuse its container/role fixtures; add a `serial_items(id serial primary key, name text, created_at timestamptz default now())` table and a `parent`/`child` pair with `child.parent_id ... REFERENCES parent ON DELETE CASCADE` in `schema_ready`, granted to the writer role incl. `USAGE` on sequences and `DELETE`)**

```python
async def test_insert_with_serial_key_previews_then_applies_without_conflict(...) -> None:
    v = validate_write("INSERT INTO public.serial_items (name) VALUES (:n)", ..., params={"n": "a"})
    preview = await connector.preview_write(v, max_preview_rows=10, statement_timeout_ms=5000, rule_checker=None)
    result = await connector.apply_write(v, expected_key_set_hash=preview.key_set_hash,
                                         statement_timeout_ms=5000, rule_checker=None)
    assert result.affected_rows == 1

async def test_insert_select_conflicts_when_its_source_rows_change(...) -> None:
    # preview INSERT INTO serial_items(name) SELECT name FROM source_names; then change a
    # source_names row as admin; apply must raise WriteConflict.

async def test_delete_preview_shows_deleted_rows_and_apply_removes_them(...) -> None:
    v = validate_write("DELETE FROM public.serial_items WHERE name = :n", ..., params={"n": "a"},
                       allow_delete=True)
    preview = await connector.preview_write(v, ...)
    assert preview.statement_kind == "delete"
    assert preview.rows[0].after is None and preview.rows[0].before["name"] == "a"
    result = await connector.apply_write(v, expected_key_set_hash=preview.key_set_hash, ...)
    assert result.affected_rows == preview.affected_count
    # row is gone when re-selected as admin
```

- [ ] **Step 3: Write the failing approval round-trip test**

`test_validated_from_approval_keeps_insert_columns`: build a `WriteProposal` with an INSERT `ValidatedWriteSQL(insert_columns=("name",))`, create the approval through the same JSON shape `create_write_approval` writes, call `validated_from_approval`, assert `.insert_columns == ("name",)` and `.statement_kind == "insert"`. Use the existing dbcontext approval test file's fixtures; if none exist for this function, test it with an `Approval`-shaped object carrying `action`/`preview` dicts.

- [ ] **Step 4: Run them to verify they fail**

Run: `uv run pytest tests/unit/connectors/test_postgres_writes.py tests/integration/test_postgres_connector.py -k "fingerprint or serial or delete or insert_select" -v`
Expected: FAIL.

- [ ] **Step 5: Implement**

`write_fingerprint` in `writes.py` (export it in `__all__`). In `_build_preview` use `write_fingerprint(sql, after_rows)`. For `delete`, the `RETURNING *` rows are the deleted rows: build each `RowDiff` with `before=` the returned row and `after=None`, and `pk` from it. In `dbcontext.py` add `"insert_columns": list(validated.insert_columns)` to both approval-action dicts and read it back in `validated_from_approval` (`tuple(action.get("insert_columns", ()))`).

- [ ] **Step 6: Run the tests**

Run: `uv run pytest tests/unit/connectors tests/integration/test_postgres_connector.py tests/unit/engine -v`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add core/connectors/postgres/writes.py core/connectors/postgres/connector.py core/engine/dbcontext.py tests/
git commit -m "fix(SPEC-022): INSERT conflict fingerprint over named columns; DELETE preview/apply rows"
```

---

### Task 3: Undo for DELETE and safe out-of-order undo (R3, R13)

**Files:**
- Modify: `core/undo/service.py`
- Test: `tests/unit/undo/test_service.py` (SQL shape), new `tests/integration/test_undo_entries.py` (real Postgres via testcontainers, same container pattern as `test_postgres_connector.py`)

**Interfaces:**
- Produces: `async def _undo_delete(conn: Any, entry: UndoLogEntry) -> bool` (re-inserts `entry.before`; `False` when a row with that primary key exists); `async def _undo_entry(conn: Any, entry: UndoLogEntry) -> tuple[bool, str | None]` (picks update / insert / delete undo by which of `before`/`after` is set, runs it inside its own savepoint, maps errors to conflict details). `apply_undo` calls `_undo_entry` per entry.
- Conflict detail strings (exact): `"no_delete_privilege"` (unchanged), `"still referenced by other rows - undo the later steps first"`, `"a row with this key exists again"`.

- [ ] **Step 1: Write the failing integration tests (`test_undo_entries.py`)**

Each test builds an `UndoLogEntry`-shaped object directly (`UndoLogEntry(...)` without persisting) and calls `_undo_entry` on a real connection as the writer role:

```python
async def test_undo_delete_reinserts_the_deleted_row(...) -> None:
    # row deleted as admin; entry.before = its full image, entry.after = None
    restored, detail = await _undo_entry(conn, entry)
    assert restored and detail is None   # row is back with identical values

async def test_undo_delete_is_conflict_when_the_key_exists_again(...) -> None:
    restored, detail = await _undo_entry(conn, entry)
    assert not restored and detail == "a row with this key exists again"

async def test_undoing_a_parent_insert_with_a_live_child_is_a_conflict_not_an_error(...) -> None:
    # parent inserted (entry.before None, entry.after = parent row); child row references it
    restored, detail = await _undo_entry(conn, entry)
    assert not restored
    assert detail == "still referenced by other rows - undo the later steps first"

async def test_a_failed_entry_does_not_roll_back_an_earlier_restored_entry(...) -> None:
    # one connection: entry A (restorable) then entry B (FK conflict); commit; A's restore persists
```

(The parent/child FK in these tests is `ON DELETE NO ACTION`, so the violation actually happens.)

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_undo_entries.py -v`
Expected: FAIL (`_undo_entry` not defined).

- [ ] **Step 3: Implement**

`_undo_delete`: `INSERT INTO {table} SELECT * FROM jsonb_populate_record(NULL::{table}, %(before)s::jsonb) WHERE NOT EXISTS (SELECT 1 FROM {table} t WHERE <pk match>)`; restored when `rowcount == 1`. Note: a table whose primary key is `GENERATED ALWAYS AS IDENTITY` needs `OVERRIDING SYSTEM VALUE` — add it (harmless for other tables). `_undo_entry`: `async with conn.transaction():` (psycopg nested = savepoint) around the chosen undo call; catch exceptions whose `type(exc).__name__` is `ForeignKeyViolation` or `InsufficientPrivilege` and return the matching detail; re-raise anything else. Remove the old whole-transaction `conn.rollback()` in `_undo_insert`. Branch: `before` and `after` set -> update; only `after` -> insert; only `before` -> delete.

- [ ] **Step 4: Run undo tests**

Run: `uv run pytest tests/unit/undo tests/integration/test_undo_entries.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add core/undo/service.py tests/unit/undo tests/integration/test_undo_entries.py
git commit -m "feat(SPEC-022): undo restores deleted rows; FK violations and missing DELETE grant become per-entry conflicts"
```

---

### Task 4: Seeded write role grants (R12)

**Files:**
- Modify: `tools/seed/roles.sql`, `core/connectors/postgres/checks.py` (~line 349-366)
- Test: `tests/integration/test_seed_roles.py`, the existing unit test for the `no_delete_truncate_create` check (find it with `rg -l no_delete_truncate_create tests`)
- Docs: `docs/specs/SPEC-001-*.md` (the dp_writer line)

- [ ] **Step 1: Write the failing tests**

In `test_seed_roles.py`: `test_dp_writer_can_insert_into_a_serial_table_and_delete` — create `t(id serial primary key, x int)` as admin after running `roles.sql`, then as `dp_writer`: `INSERT INTO t (x) VALUES (1)` succeeds and `DELETE FROM t WHERE x = 1` succeeds; `TRUNCATE t` still fails with `InsufficientPrivilege`. For the check text: assert the warning detail no longer contains "blocked anyway" and still names TRUNCATE/CREATE.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/integration/test_seed_roles.py -v`
Expected: FAIL (permission denied for sequence).

- [ ] **Step 3: Implement**

`roles.sql`: grant `SELECT, INSERT, UPDATE, DELETE` (tables, plus default privileges), `GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO dp_writer` and `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO dp_writer`; update the header comment. `checks.py`: split the warning so DELETE reads "DELETE on: ... (used by delete tools)" and TRUNCATE/CREATE keep "(allowed; the platform blocks these statements anyway)". Update SPEC-001's dp_writer description with a pointer to SPEC-022 R12.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/integration/test_seed_roles.py tests/unit/connectors -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tools/seed/roles.sql core/connectors/postgres/checks.py tests docs/specs/SPEC-001-*.md
git commit -m "feat(SPEC-022): dp_writer gets DELETE and sequence USAGE"
```

---

### Task 5: Foreign-key on-delete rule in the schema snapshot

**Files:**
- Modify: `core/connectors/base.py` (`ForeignKeySnapshot` ~line 80), `core/connectors/postgres/introspection.py` (query ~72, FK build ~195-209)
- Test: `tests/integration/test_postgres_connector.py` (introspection test)
- Docs: `docs/architecture/db-gateway.md` (snapshot field list)

**Interfaces:**
- Produces: `ForeignKeySnapshot.on_delete: Literal["no_action","restrict","cascade","set_null","set_default"] | None = None` (`None` = snapshot taken before this field existed).

- [ ] **Step 1: Failing test** — `test_introspect_records_fk_on_delete_rule`: the Task 2 `child -> parent ON DELETE CASCADE` FK introspects with `on_delete == "cascade"`; a plain FK with `"no_action"`.
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_postgres_connector.py -k on_delete -v` → FAIL.
- [ ] **Step 3: Implement** — select `con.confdeltype` in the constraint query; map `a/r/c/n/d` to the five literals.
- [ ] **Step 4: Run** the connector integration tests and `uv run pytest tests/unit/analyzer -q` (snapshots are hashed; content hash changes are expected, behavior is not) → PASS.
- [ ] **Step 5: Commit** `feat(SPEC-022): record each foreign key's on-delete rule in the schema snapshot`.

---

### Task 6: Tool shape, shared write-tool validator and effect flags (R1, R2, R4)

**Files:**
- Modify: `core/channels/mcp/tool_spec.py`, `core/common/settings.py`
- Create: `core/channels/mcp/write_tool.py`
- Test: `tests/unit/channels/mcp/test_tool_spec.py`, new `tests/unit/channels/mcp/test_write_tool.py`

**Interfaces:**
- Consumes: `validate_write(..., allow_delete=True)` (Task 1), `ForeignKeySnapshot.on_delete` (Task 5).
- Produces (in `tool_spec.py`): `StepRef(step: int >= 1, column: str)`, `WriteStep(sql: str (min 1), refs: dict[str, StepRef] = {})`, `ToolEffects(kinds: tuple[Literal["insert","update","delete"], ...], tables_written: tuple[str, ...], multi_statement: bool, multi_row: bool, cascades_to: tuple[str, ...], undo: Literal["full","partial"])`; `ToolSpec.sql: str = ""`, `ToolSpec.steps: tuple[WriteStep, ...] = ()`, `ToolSpec.effects: ToolEffects | None = None`; `WRITE_POLICY_PATTERN = r"^(auto|always|auto_if_rows_under:\d+)$"` with `N >= 1` and no upper bound; `ToolSpec.statements() -> tuple[WriteStep, ...]` (returns `steps`, or `(WriteStep(sql=self.sql),)` for a single-statement write tool). Model validator: exactly one of non-empty `sql`/`steps`; `steps` requires `kind == "write"` and `len >= 2`.
- Produces (in `write_tool.py`):
  - `def placeholders(sql: str) -> frozenset[str]` (sqlglot `exp.Placeholder` names).
  - `def validate_write_tool(*, sql: str, steps: Sequence[WriteStep], params_schema: dict[str, object], writable_tables: dict[str, tuple[str, ...]], readable_tables: frozenset[str], tables_by_name: Mapping[str, TableSnapshot], max_steps: int) -> ValidatedWriteTool` where `ValidatedWriteTool` is a frozen dataclass `(tables: tuple[str, ...], effects: ToolEffects)`. Raises `SqlRejected`; messages start with `"statement {n}: "`.
  - `def compute_effects(validated: Sequence[ValidatedWriteSQL], sql_texts: Sequence[str], tables_by_name: Mapping[str, TableSnapshot]) -> ToolEffects`.
- Settings: `mcp_max_write_steps: int = 20`, `mcp_write_row_limit: int | None = None`.

Effect rules (exact, from the spec R4): `multi_row` is `False` only when every UPDATE/DELETE `WHERE` is an AND-conjunction that contains `pk_col = :placeholder` for every primary-key column, and every INSERT is a single-row `VALUES`; otherwise `True`. `cascades_to`: from each DELETE target, follow every table whose foreign key references it with `on_delete in {"cascade","set_null","set_default"}`, recursively (visited set), sorted. An FK with `on_delete is None` on such a path counts as unknown: add that child table to `cascades_to`. `undo = "partial"` iff `cascades_to` is non-empty.

- [ ] **Step 1: Write failing tests (`test_write_tool.py`)** — one per AC1/AC9 case, using a synthetic `tables_by_name` (`public.orders(id pk)`, `public.order_lines(id pk, order_id -> orders ON DELETE CASCADE)`, `public.notes(id pk, order_id -> orders NO ACTION)`):

```python
def test_parent_then_child_with_ref_validates_and_reports_effects() -> None:
    r = validate_write_tool(sql="", steps=[
        WriteStep(sql="INSERT INTO public.orders (status) VALUES (:status)"),
        WriteStep(sql="INSERT INTO public.order_lines (order_id, qty) VALUES (:order_id, :qty)",
                  refs={"order_id": StepRef(step=1, column="id")})],
        params_schema=_schema("status", "qty"), ..., max_steps=20)
    assert r.effects.kinds == ("insert",) and r.effects.multi_statement and not r.effects.multi_row

def test_ref_to_same_or_later_step_is_rejected() -> None:  # code invalid_step_reference, "statement 2:"
def test_ref_column_not_a_primary_key_is_rejected() -> None:  # invalid_step_reference
def test_ref_name_equal_to_a_property_is_rejected() -> None:  # invalid_step_reference
def test_placeholder_neither_property_nor_ref_is_rejected() -> None:  # parameter_mismatch
def test_unused_property_is_rejected() -> None:  # parameter_mismatch, names the property
def test_same_property_used_by_two_statements_is_fine() -> None:  # Review Focus 4
def test_more_than_max_steps_is_rejected() -> None:  # too_many_steps with max_steps=3, 4 steps
def test_delete_by_primary_key_is_single_row() -> None:
def test_delete_by_non_key_column_is_multi_row() -> None:
def test_delete_from_cascade_parent_lists_child_and_partial_undo() -> None:
    assert r.effects.cascades_to == ("public.order_lines",) and r.effects.undo == "partial"
def test_delete_from_no_action_parent_is_full_undo() -> None:
def test_unknown_on_delete_rule_is_treated_as_partial() -> None:
def test_single_statement_write_tool_gets_effects_too() -> None:
```

In `test_tool_spec.py`: `test_steps_on_read_tool_rejected`, `test_one_step_rejected_use_sql`, `test_sql_and_steps_both_set_rejected`, `test_auto_policy_and_large_threshold_accepted` (`"auto"`, `"auto_if_rows_under:5000"`), `test_threshold_zero_rejected`, `test_stored_scope_without_steps_or_effects_loads` (Review Focus 5: a dict shaped like today's stored entry with `write_policy="auto_if_rows_under:5"`).

- [ ] **Step 2: Run** `uv run pytest tests/unit/channels/mcp/test_write_tool.py tests/unit/channels/mcp/test_tool_spec.py -v` → FAIL.
- [ ] **Step 3: Implement** the models, settings and `write_tool.py`. Per statement, the params passed to `validate_write` are `{p: None for p in placeholders(stmt) }` after checking every placeholder is a property or that statement's ref; a ref is checked against the earlier statement's `ValidatedWriteSQL.pk_columns`.
- [ ] **Step 4: Run** `uv run pytest tests/unit/channels/mcp -v` and `uv run mypy core/channels/mcp` → PASS.
- [ ] **Step 5: Commit** `feat(SPEC-022): multi-statement tool shape, shared write-tool validator, computed effect flags`.

---

### Task 7: MCP policy rule set and `ctx.db` changes (R8, R7 data source)

**Files:**
- Modify: `core/policy/rules.py`, `core/engine/dbcontext.py` (`propose_write` ~209, `reevaluate_write` ~401, new `written_keys`), `core/blocks/base.py` (the `ctx.db` protocol), `core/blocks/testing.py` (if it implements the protocol)
- Test: `tests/unit/policy/test_rules.py`, `tests/unit/engine/` (dbcontext tests)

**Interfaces:**
- Produces: `SqlAllowList(allowed_kinds: frozenset[str] = frozenset({"update","insert"}))`; `NoDeleteNoDdl` unchanged for `DEFAULT_RULES`; new `NoDdl` (blocks only `"ddl"`); `McpWritePolicy` blocks only when `ctx.settings.get("mcp_write_row_limit")` is not `None` and exceeded (code `mcp_row_limit`, unchanged message shape); `MCP_WRITE_RULES = (ReadOnlyByDefault(), SqlAllowList(frozenset({"update","insert","delete"})), NoDdl(), ConfirmedRules(), NodeApprovalPolicy(), McpWritePolicy())` (no `RowLimit`).
- `propose_write(self, sql, params, *, node_approval_mode, allowed_tables=None, rules: Sequence[PolicyRule] | None = None, allow_delete: bool = False) -> WriteProposal` (`None` -> `DEFAULT_RULES`; the old `extra_rules` parameter is removed - its only caller is `mcp_write`); `reevaluate_write(..., rules=None)` same. Both put `"mcp_write_row_limit": self.settings.mcp_write_row_limit` into `PolicyContext.settings`.
- `async def written_keys(self) -> list[dict[str, Any]]` on `EngineDbContext` and the protocol: `primary_key` of this step's `UndoLogEntry` rows ordered by `id`.

- [ ] **Step 1: Failing tests** — `test_mcp_rules_allow_delete`, `test_default_rules_still_block_delete`, `test_mcp_rules_do_not_force_approval_over_1000_rows` (affected 5000, mode `auto` -> `allow`), `test_mcp_row_limit_applies_only_when_set` (unset -> allow; 100 with affected 101 -> block `mcp_row_limit`), `test_node_approval_auto_never_escalates`; dbcontext: `test_written_keys_reads_this_steps_undo_entries` (uses the existing dbcontext test DB fixture if present, else an integration test in `tests/integration/test_engine_runtime.py` style).
- [ ] **Step 2: Run** `uv run pytest tests/unit/policy tests/unit/engine -v` → FAIL.
- [ ] **Step 3: Implement.** Pass `allow_delete` to `validate_write` in `propose_write`.
- [ ] **Step 4: Run** `uv run pytest tests/unit -q` (expect only the 4 known `MCP_ONLY_MODE` failures in `test_workflows_routes.py`) and `uv run mypy apps core` → PASS otherwise.
- [ ] **Step 5: Commit** `feat(SPEC-022): MCP write rule set without forced limits; DELETE on the MCP path; ctx.db.written_keys`.

---

### Task 8: `mcp_write` value passing and written keys (R6, R7)

**Files:**
- Modify: `core/blocks/mcp_write.py`
- Test: `tests/unit/blocks/test_mcp_write.py` (extend `FakeWriteDb`: `rules`/`allow_delete` kwargs instead of `extra_rules`, `written: list[dict]` returned by `written_keys()`)

**Interfaces:**
- Consumes: Task 7's `propose_write(..., rules=, allow_delete=)`, `written_keys()`, `MCP_WRITE_RULES`.
- Produces: `ParamRef(node: str, column: str)`; `McpWriteConfig.param_refs: dict[str, ParamRef] = {}`; `McpWriteConfig.approval` pattern `^(auto|always|auto_if_rows_under:\d+)$` with `N >= 1`; `McpWriteOutput.written_keys: list[dict[str, Any]] = []`; `affected_rows` falls back to `len(written_keys)` when the apply result's is `None`.

- [ ] **Step 1: Failing tests**

```python
async def test_ref_is_resolved_from_the_earlier_nodes_single_written_row() -> None:
    db = FakeWriteDb(proposal=..., apply_result={"affected_rows": 1, "undo_step_id": "s"}, written=[{"id": 9}])
    await McpWriteBlock().run(FakeCtx(db=db), _config(param_refs={"order_id": ParamRef(node="write_1", column="id")},
        params={"qty": 2}), {"write_1": {"written_keys": [{"id": 41}]}})
    assert db.seen_params == {"qty": 2, "order_id": 41}

async def test_ref_to_a_node_that_wrote_two_rows_fails_closed() -> None:  # ambiguous_step_reference, propose never called
async def test_ref_to_a_node_that_wrote_zero_rows_fails_closed() -> None:
async def test_ref_column_missing_from_written_key_fails_closed() -> None:
async def test_ref_to_an_update_step_uses_its_written_keys() -> None:  # Review Focus 2
async def test_output_includes_written_keys_and_reconciled_row_count() -> None:  # apply_result affected_rows None -> len(written)
async def test_mcp_write_uses_the_mcp_rule_set_and_allows_delete() -> None:  # seen_rules is MCP_WRITE_RULES, seen_allow_delete True
async def test_auto_policy_is_accepted() -> None:
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/blocks/test_mcp_write.py -v` → FAIL.
- [ ] **Step 3: Implement** ref resolution before `propose_write` (only on the first, non-signal path; the approval path already carries resolved params). Update `NODE_SPEC.description` to "Runs one MCP write tool statement (INSERT, UPDATE or DELETE), scoped to the endpoint's tables."
- [ ] **Step 4: Run** the block tests, then `make docs-nodes` (regenerates `docs/workflow/nodes/mcp_write.md`).
- [ ] **Step 5: Commit** `feat(SPEC-022): mcp_write resolves refs from an earlier step's written keys`.

---

### Task 9: Execution: N-node runs and per-step results (R5, R9)

**Files:**
- Modify: `core/channels/mcp/execute.py`, `apps/mcp/dispatch.py`, `apps/api/routes/mcp_endpoints.py` (`TestCallResponse` and its builder ~line 760)
- Test: new `tests/unit/channels/mcp/test_execute_write.py`, existing `apps/mcp` dispatch tests (`rg -l _build_tool_types tests`)

**Interfaces:**
- Consumes: `ToolSpec.statements()`, `placeholders()` (Task 6), `ParamRef` (Task 8).
- Produces:
  - `def build_write_run_definition(tool: ToolSpec, arguments: dict[str, Any]) -> dict[str, Any]` (single statement: one node `write`, today's exact config plus nothing new; multi: nodes `write_1..write_N`, edges `write_k -> write_k+1`, each `config.params = {k: arguments.get(k) for k in placeholders(stmt) if k not in stmt.refs}`, `config.param_refs = {name: {"node": f"write_{ref.step}", "column": ref.column}}`).
  - `@dataclass(frozen=True) class WriteStepResult(index: int, node_id: str, status: str, affected_rows: int | None)`.
  - `WriteToolResult.steps: tuple[WriteStepResult, ...] = ()`, `ToolCallOutcome.steps` same, `TestCallResponse.steps: list[dict] | None`, MCP `structured_content["steps"]`.
  - `def summarize_write_run(run_status: str, run_error: str | None, run_error_code: str | None, steps: Sequence[StepRow], total_statements: int, run_id: str) -> WriteToolResult` where `StepRow` is a small frozen dataclass `(node_id, status, output, suspend_kind, suspend_ref)`; `_poll_run` and `write_status` load `Step` rows with `node_type == "mcp_write"` for the run, order by node id index, and call it.
  - `def effects_summary(effects: ToolEffects | None) -> str` (e.g. `"[effects: deletes; many rows; 2 tables; may cascade into public.order_lines; undo partial]"`, empty string when `None`) used by `dispatch._build_tool_types` as a description suffix.
- Message copy (exact): pending `"statement {k} of {n} awaits approval in the Datapilot UI"`; stopped `"statement {k} of {n} was not applied ({reason}); statements 1-{k-1} were applied and were not rolled back - undo them from run {run_id}"` (for `k == 1` drop the second clause).

- [ ] **Step 1: Failing tests**

```python
def test_single_statement_definition_is_unchanged() -> None:
    d = build_write_run_definition(_tool(sql="UPDATE ..."), {"id": 1, "status": "x"})
    assert [n["id"] for n in d["nodes"]] == ["write"] and d["edges"] == []

def test_multi_statement_definition_chains_nodes_and_splits_params() -> None:
    d = build_write_run_definition(_parent_child_tool(), {"status": "new", "qty": 2})
    assert [n["id"] for n in d["nodes"]] == ["write_1", "write_2"]
    assert d["edges"] == [{"from": "write_1", "to": "write_2"}]   # match the engine's edge key names
    assert d["nodes"][0]["config"]["params"] == {"status": "new"}
    assert d["nodes"][1]["config"]["param_refs"] == {"order_id": {"node": "write_1", "column": "id"}}

def test_summary_all_applied_totals_rows() -> None:
def test_summary_blocked_at_statement_2_says_statement_1_applied() -> None:
def test_summary_pending_at_statement_2_names_it() -> None:
def test_effects_summary_text() -> None:
def test_stored_old_tool_is_listed_and_dispatched_as_before() -> None:  # Review Focus 5
```

(Check `core/workflows` for the real edge key names before writing the edge assertion.)

- [ ] **Step 2: Run** `uv run pytest tests/unit/channels/mcp/test_execute_write.py -v` → FAIL.
- [ ] **Step 3: Implement**; `start_write_tool` uses `build_write_run_definition`.
- [ ] **Step 4: Run** `uv run pytest tests/unit/channels tests/unit/api -q` → PASS (apart from the 4 known failures).
- [ ] **Step 5: Commit** `feat(SPEC-022): multi-statement write tools run as chained mcp_write steps with per-step results`.

---

### Task 10: API surface (R8 API, R1/R2 wiring)

**Files:**
- Modify: `apps/api/routes/mcp_endpoints.py` (`ToolIn` ~66, `McpEndpointCreateRequest` ~80, the patch request model, `ToolOut` ~94, `_validate_and_build_tool` ~291, create ~360-390, patch ~485-560, `_tool_out` ~436)
- Test: new `tests/unit/api/test_mcp_endpoint_write_tools.py` (follow `test_mcp_analysis_gate.py`'s fixture pattern)
- Regenerate: `make openapi`, `make client`
- Docs: `docs/api/endpoints/mcp.md`

**Interfaces:**
- Consumes: `validate_write_tool` (Task 6), settings.
- Produces: `ToolIn.sql: str = ""`, `ToolIn.steps: list[WriteStep] = []`; `McpEndpointCreateRequest.acknowledge_delete_tools: bool = False` (also on the patch request); `ToolOut.steps: list[WriteStep]`, `ToolOut.effects: ToolEffects | None`. `_validate_and_build_tool` calls `validate_write_tool` for every write tool (single or multi) and stores `effects`; read tools unchanged. Missing delete acknowledgement -> `422 acknowledgment_required` with message `"set acknowledge_delete_tools to add tools that delete rows"`.

- [ ] **Step 1: Failing tests** — `test_create_with_multi_statement_tool_returns_steps_and_effects`, `test_create_rejects_invalid_ref_with_statement_number` (422, code `invalid_step_reference`, message contains `"statement 2"`), `test_delete_tool_requires_delete_acknowledgement`, `test_sql_only_tool_in_still_accepted`, `test_patch_adds_a_multi_statement_tool`.
- [ ] **Step 2: Run** `uv run pytest tests/unit/api/test_mcp_endpoint_write_tools.py -v` → FAIL.
- [ ] **Step 3: Implement**; then `make openapi` and `make client`.
- [ ] **Step 4: Update `docs/api/endpoints/mcp.md`** (tool `steps`/`effects`, `write_policy: auto`, `acknowledge_delete_tools`, test-call `steps`, error codes `invalid_step_reference`, `too_many_steps`, `unbounded_delete`, `ambiguous_step_reference`). Run `make docs-check`: only the 5 pre-existing problems remain.
- [ ] **Step 5: Commit** `feat(SPEC-022): API accepts multi-statement and delete tools and returns their effects`.

---

### Task 11: LLM drafting of multi-statement tools (R10)

**Files:**
- Modify: `core/channels/mcp/synthesize.py` (`CandidateTool` ~56, `RESPONSE_SCHEMA` ~113, `_build_prompt`/`_build_repair_prompt`, `_validate_candidate` ~263)
- Create: `core/channels/mcp/prompts/synthesize_tools.v2.md`, `synthesize_tools_repair.v2.md` (copy v1, then add the multi-statement/DELETE guidance from spec R10)
- Test: `tests/unit/channels/mcp/test_synthesize.py`

**Interfaces:**
- Consumes: `validate_write_tool`, `WriteStep`.
- Produces: `CandidateTool.steps: list[WriteStep]` parsed from a JSON-encoded string (like `params_schema`; unparsable -> `[]`); `RESPONSE_SCHEMA` item gains required `"steps": {"type": "string"}`; prompts referenced as `synthesize_tools.v2.md`/`synthesize_tools_repair.v2.md`. Write candidates go through `validate_write_tool`; the LLM's `effects` (if any) is never read.

- [ ] **Step 1: Failing tests** — `test_multi_statement_candidate_becomes_tool_with_steps_and_effects` and `test_candidate_with_bad_ref_lands_in_failed_with_statement_number`, using the existing fake-LLM fixture; `test_response_schema_is_strict_mode_valid` (every object has `additionalProperties: false` and lists all properties in `required`).
- [ ] **Step 2: Run** `uv run pytest tests/unit/channels/mcp/test_synthesize.py -v` → FAIL.
- [ ] **Step 3: Implement.** Keep the existing one-LLM-call-per-draft invariant (`len(handle.fake.call_log) == 1` test must still pass).
- [ ] **Step 4: Run** `uv run pytest tests/unit/channels/mcp -v` → PASS.
- [ ] **Step 5: Commit** `feat(SPEC-022): LLM drafts multi-statement and delete tools (prompt v2)`.

---

### Task 12: Web UI (R9 UI, delete acknowledgement, deleted-row preview)

**Files:**
- Modify: `apps/web/src/components/mcp/McpEndpointDetail.tsx` (`ToolCard` ~105, test-call result ~727), `ToolDraftReview.tsx` (~104), `McpEndpointCreateWizard.tsx` (~226, ~289), `apps/web/app/(app)/approvals/[id]/page.tsx` (~25, ~174-190)
- Test: the existing vitest files next to these components (`*.test.tsx`)

**Interfaces:**
- Consumes: regenerated `ToolOut.steps`, `ToolOut.effects`, `TestCallResponse.steps` from Task 10's `make client`.

- [ ] **Step 1: Failing vitest tests** — `ToolCard renders numbered statements and "<- statement 1's id" refs`; `ToolCard renders effect badges (Deletes, Many rows, Cascades into public.order_lines, Undo partial)`; `wizard keeps Save disabled until the delete acknowledgement is ticked when a drafted tool deletes`; `test-call panel lists per-step status and affected rows`; `approval page renders a deleted row (after = null) as "deleted"`.
- [ ] **Step 2: Run** `cd apps/web && pnpm exec vitest run src/components/mcp app` → FAIL.
- [ ] **Step 3: Implement.** Multi-statement tools show statements read-only (inline SQL editing stays for single-statement tools). The wizard sends `acknowledge_delete_tools: true` only after the user ticks "I understand these tools can delete data".
- [ ] **Step 4: Run** vitest, `pnpm exec tsc --noEmit -p .`, `pnpm exec eslint` on changed files → PASS. Rebuild and restart the web container (Global Constraints). Browser verification is done by the owner (he drives the browser; do not use browser automation) — list what to click in the handoff message.
- [ ] **Step 5: Commit** `feat(SPEC-022): UI shows statements, effect flags, per-step results and requires delete acknowledgement`.

---

### Task 13: Docs, ADRs and spec status

**Files:**
- Create: `docs/adr/ADR-020-sequential-multi-statement-write-tools.md`, `docs/adr/ADR-021-insert-conflict-fingerprint.md` (use `docs/adr/_template.md`)
- Modify: `docs/specs/SPEC-022-multi-statement-write-tools.md` R8: add "MCP writes also do not get SPEC-009's platform `RowLimit` rule (approve above `WRITE_ROW_LIMIT_APPROVE`, block above `WRITE_ROW_LIMIT_BLOCK`); `DEFAULT_RULES` for agent workflows keep it" (found while planning; it falls under the owner's no-forced-limits decision)
- Modify: `docs/architecture/db-gateway.md` (DELETE in the write path, INSERT fingerprint, `on_delete`), `docs/specs/SPEC-009-*.md`, `SPEC-013-mcp-channel.md`, `SPEC-017-prompt-driven-mcp-tools.md` (one-line pointers where they state the old rule), `docs/specs/BACKLOG.md` (this spec; follow-ups "atomic multi-statement writes", "cascade capture for undo")

- [ ] **Step 1: Write the ADRs and pointers.** ADR-020: sequential non-atomic execution, single-row primary-key refs, effect flags instead of forced limits, MCP rule set without `RowLimit`, no cascade capture; alternatives = the three approaches in SPEC-022; reversal criteria = an owner need for all-or-nothing writes. ADR-021: why INSERT fingerprints named-column values (sequence values are not rolled back), what it still detects (`INSERT ... SELECT` source changes), what it gives up.
- [ ] **Step 2: Run** `make docs-check` → only the 5 pre-existing problems.
- [ ] **Step 3: Commit** `docs(SPEC-022): ADR-020/021, gateway doc, spec pointers, backlog`.

---

### Task 14: Live end-to-end check (AC15) and spec "Implemented" section

**Files:**
- Create: `tools/e2e/__init__.py`, `tools/e2e/spec022_live_check.py`
- Modify: `docs/specs/SPEC-022-multi-statement-write-tools.md` (status `implemented`, "Implemented" section with commands, date, results)

**Interfaces:**
- Consumes: the deployed stack (api :8000 via the web proxy or directly, mcp :8001), the existing `pagila` connection (`sample-db`, has a write login and a succeeded analysis).

- [ ] **Step 1: Deploy** all changed Python to `api`, `worker`, `mcp` and restart (Global Constraints); rebuild `web`.
- [ ] **Step 2: Prepare the database.** As the `sample-db` admin: re-run `tools/seed/roles.sql` against `pagila`; create `public.e2e_parent(id serial primary key, name text not null)` and `public.e2e_child(id serial primary key, parent_id int not null references public.e2e_parent on delete cascade, qty int not null)`. Refresh the connection's snapshot (`POST /v1/connections/{id}/schema-snapshots`).
- [ ] **Step 3: Write the script** `spec022_live_check.py` (httpx; reads the admin login and connection id from environment variables; never prints secrets). It creates one endpoint on `[public.e2e_parent, public.e2e_child]` with these tools and `acknowledge_write_tools`/`acknowledge_delete_tools` true:
  - `create_parent_with_child` (`auto`): INSERT parent; INSERT child with `parent_id` ref -> statement 1 `id`.
  - `create_parent_with_child_approved` (`always`): same two statements.
  - `create_then_bad_child` (`auto`): INSERT parent; INSERT child with `qty` violating `NOT NULL` -> statement 2 fails.
  - `delete_parent` (`auto`): `DELETE FROM public.e2e_parent WHERE id = :id`.
  Then, through the MCP endpoint (`POST {mcp}/mcp/` JSON-RPC `tools/call`, `Accept: application/json, text/event-stream`, Bearer token), it asserts and prints PASS/FAIL per case:
  - AC3: both rows exist; `child.parent_id == parent.id`; `affected_rows == 2`.
  - AC4: parent exists, no child; result names statement 2 and says statement 1 was applied.
  - AC6: `pending_approval` for statement 1 -> approve via `POST /v1/approvals/{id}/decide` (check the approvals API doc for the exact route) -> poll `get_write_status` -> pending for statement 2 -> approve -> both rows exist.
  - AC7: undo statement 1 first -> conflict "undo the later steps first"; undo statement 2 then 1 -> rows gone.
  - AC8: `delete_parent` on a parent without children removes it; undo re-inserts it.
  - Cascade: the `delete_parent` tool's `effects` show `cascades_to == ["public.e2e_child"]`, `undo == "partial"`; deleting a parent with a child removes both rows.
  - AC10: AC3 itself proves inserts with serial keys apply without endless conflict.
  Verification reads the customer tables directly as the admin, outside the platform.
- [ ] **Step 4: Run it** `uv run python -m tools.e2e.spec022_live_check` → every case PASS. Fix any bug found (test first, then fix, redeploy, re-run) — each fix is its own commit.
- [ ] **Step 5: Clean up** the `e2e_*` tables and the test endpoint (the script drops them at the end unless `--keep`).
- [ ] **Step 6: Final checks** `make check` (lint, types, tests, docs-check; report the known pre-existing failures explicitly). Set the spec's status to `implemented`, add the "Implemented" section (commands, date, per-AC result, links to code/tests).
- [ ] **Step 7: Commit** `test(SPEC-022): live end-to-end check through the MCP endpoint; spec implemented`.
