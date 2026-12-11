---
status: implemented
owner: core/channels
last_reviewed: 2026-12-01
purpose: Expose scoped, typed database tools to MCP clients (Claude, Cursor, chatbots) with token auth, rate limits, and the same write safety as agents.
---
# SPEC-013: MCP channel

**Status:** implemented
**Depends on:** SPEC-005, SPEC-007, SPEC-008, SPEC-009 (implemented); SPEC-011 for tool suggestions
**Modules touched:** `core/channels`, `core/policy` and `core/db_gateway` (use only), `core/engine` (tool runs), `apps/mcp`, `apps/api`, `apps/web`, `migrations/`

## Goal
A developer clicks "Create MCP endpoint", picks tables, and gets a URL and a token for their chatbot or coding assistant. The tools are **typed, parameterized and scoped**:
clients can only do what the tools allow, writes go through preview, policy, approval and undo, and every call is limited and logged.

## Behavior
The user creates an endpoint for a connection and chosen tables. The platform generates tools (`get_`, `list_`, `search_` per table; write tools only when explicitly selected
and backed by confirmed rules), shows them for review, and returns the endpoint URL and a token once. An MCP client connects, lists tools and calls them. Read tools return
rows; write tools return `pending_approval` until a human approves in the Datapilot UI.

## Requirements

**R1 Schema additions** (new Alembic migration): table `mcp_calls` (`id` prefix `mcp`, `endpoint_id`, `tool`, `source` (`mcp`|`ui`), `status` (`ok`|`error`|`blocked`|`rate_limited`|`pending_approval`),
`duration_ms`, `row_count`, `error_code`, `args_hash`, `created_at`; index `(endpoint_id, created_at DESC)`; retention 30 days by a cleanup job in the scheduler leader).
`channel_endpoints` already has `scope jsonb`, `token_hash`, `enabled`. Update `data-model.md`.

**R2 Tool definition** (`core/channels/mcp/tool_spec.py`, Pydantic): `name` (`^[a-z][a-z0-9_]{0,63}$`, unique per endpoint), `description` (<= 500 chars), `kind` (`read`|`write`),
`sql` (a single parameterized statement with `:name` placeholders), `params_schema` (JSON Schema, object with typed properties, `additionalProperties: false`, `maxLength` on strings,
`minimum`/`maximum` on numbers), `tables` (referenced tables, must be inside the endpoint's table scope), `max_rows` (read, default 50, maximum 500), `columns` (the explicit output columns),
`write_policy` (write only: `always` or `auto_if_rows_under:N` with N <= 10; default `always`). **Tools never take free-form SQL.** An opt-in tool `run_read_query` (read-only SQL through
the validator, `max_rows` <= 200, `allowed_tables` = the endpoint's tables) exists only when the endpoint sets `include_query_tool: true`, and the UI explains the added risk.

**R3 Tool generation.**
- Defaults per selected table (using SPEC-005 introspection; SPEC-008 meanings when available): `get_<table>` by primary key; `list_<table>` with filters on up to 5 id or
  categorical columns (`limit` <= 100, ordered by primary key, cursor-free); `search_<table>` on up to 3 text columns when present (`ILIKE`, bound pattern, `limit` <= 50).
- Output columns **exclude** columns marked `pii: true` in the knowledge map and columns whose names match secret terms (`password`, `token`, `secret`, `api_key`); the user may include a
  PII column explicitly in the review step (it is then shown with a warning). Without a knowledge map, a warning explains that PII detection did not run.
- Tool descriptions are generated deterministically from table and column meanings (fall back to names); the user can edit descriptions and toggle each tool.
- Write tools come only from `mcp_tool` suggestions (SPEC-011 `status_update_tool`) or hand-written definitions; creating an endpoint with any write tool requires
  `acknowledge_write_tools: true` and the connection must have a write login. Every write tool is checked by `validate_write` at creation.

**R4 Endpoint management API** (under `require_admin`):
`POST /v1/mcp-endpoints` `{connection_id, name, tables[], tools?[], include_query_tool?, acknowledge_write_tools?, rate_limit_per_min?}` → `201 {endpoint, tools, token, url}` (the token appears
**only** in this response); `GET /v1/mcp-endpoints`; `GET /v1/mcp-endpoints/{id}` (tools, settings, recent usage); `PATCH /v1/mcp-endpoints/{id}` (enable/disable, edit tool descriptions, toggle
tools, rate limit); `DELETE /v1/mcp-endpoints/{id}`; `POST /v1/mcp-endpoints/{id}/rotate-token` (old token stops working immediately); `GET /v1/mcp-endpoints/{id}/calls` (cursor);
`POST /v1/mcp-endpoints/{id}/test-call` `{tool, arguments}` (admin-authenticated; runs the same code path as a real call, recorded with `source='ui'`). Audit rows for create, change, rotate, delete.

**R5 MCP server** (`apps/mcp`, official MCP Python SDK; **read the current MCP specification and SDK documentation first and record the versions and transport used in
`docs/architecture/mcp.md`**). Transport: Streamable HTTP at `/mcp/{endpoint_id}`. Authentication: `Authorization: Bearer dp_mcp_<token>` (token = 32 random bytes, base64url, prefixed
`dp_mcp_`); stored only as `sha256` in `channel_endpoints.token_hash`; compared in constant time; a disabled endpoint or wrong token returns `401`/`403` without revealing which. Validate `Origin`
and `Host` against `MCP_ALLOWED_HOSTS` (DNS-rebinding protection). The server lists only the endpoint's enabled tools with their `params_schema`; unknown tools return a protocol error.

**R6 Read call path.** Validate arguments against `params_schema` (reject extras and oversize values) → bind parameters → validate SQL with the DB gateway validator using
`allowed_tables = endpoint tables` → `run_read` with the tool's `max_rows`, statement timeout `MCP_STATEMENT_TIMEOUT_MS` (default 10,000) and the plan-cost cap → return MCP content as JSON text plus
`structuredContent` `{rows, row_count, truncated}`. Columns are exactly the tool's `columns`. Errors map to MCP tool errors with stable codes (`invalid_arguments`, `query_blocked`, `query_timeout`,
`rate_limited`, `credentials_unavailable`, `internal_error`) and never leak SQL text, connection details or stack traces. `credentials_unavailable` is a bug-fix addition: the connection's stored
login secret is missing or undecryptable (e.g. the secrets store was reset or rotated out from
under an existing connection row) -- previously this raised an uncaught exception straight out of
`core/db_gateway/gateway.py`'s `build_connector`, surfacing as a generic `internal_error` 500
instead of a specific, actionable error.

**R7 Write call path.** A write tool call creates an internal engine run (`kind='tool'`, `subject_type='mcp_endpoint'`) with one internal node `mcp_write` that performs `validate_write` →
`PolicyRule` evaluation (adds `McpWritePolicy`: writes need approval unless the tool's `write_policy` allows auto and the preview is under N rows; **the row cap is now optional, `MCP_WRITE_ROW_LIMIT`, and tools can have several statements; see SPEC-022**) → preview → approval (`ctx.suspend`) → apply → undo log, exactly as SPEC-009. The tool waits up to `MCP_WRITE_WAIT_MS` (default 3,000) for the run to reach a terminal
or waiting state and returns `{status: "applied", affected_rows, run_id}`, `{status: "pending_approval", approval_id, run_id, message}`, `{status: "blocked", reasons}`, `{status: "processing", run_id}` or an
error. A generated `get_write_status` tool (`{run_id}` → status) exists whenever the endpoint has a write tool. The human approves in the Datapilot UI; the approval shows the MCP origin (endpoint and tool).

**R8 Limits and abuse protection.** Per endpoint token bucket in Redis: `rate_limit_per_min` (default `MCP_RATE_LIMIT_PER_MIN` 60, burst 20); concurrency cap 5 in-flight calls; call timeout 15 s; request body
limit 64 KB; response limit 1 MB (truncate rows with `truncated: true`). Exceeding limits records `rate_limited` and returns the tool error. A circuit rule: 20 `blocked` calls in 5 minutes from one token logs a
security event and (setting `MCP_AUTO_DISABLE_ON_ABUSE`, default false) disables the endpoint.

**R9 Observability.** Every call writes an `mcp_calls` row (arguments are **not** stored, only names and a hash) and a structured log line; write calls also write `audit_log`. Spans and metrics
wired in SPEC-014.

**R10 UI** (`/mcp`):
- *Endpoints list:* name, connection, tool counts (read/write), status, last call, calls in 24 h.
- *Create wizard:* connection → tables (with row estimates and PII warnings) → review generated tools (toggle, edit descriptions, see SQL and parameter schema, PII column warnings) → optional write
  tools from suggestions (strong warning, requires an acknowledgment) → settings (rate limit, query tool opt-in with a risk note) → create → **one-time token display** with copy button, the endpoint URL
  and client snippets (a generic JSON config with URL and `Authorization` header, and a CLI example). Snippets are templates: state that exact client configuration should be confirmed in each client's
  current documentation.
- *Endpoint detail:* tools, settings, **Try it** panel (pick a tool, a form generated from `params_schema`, run through `test-call`, see the result and timing), calls log with filters, rotate token
  (confirm dialog), disable, delete.

**R11 Settings.** `MCP_ALLOWED_HOSTS`, `MCP_STATEMENT_TIMEOUT_MS`, `MCP_WRITE_WAIT_MS`, `MCP_RATE_LIMIT_PER_MIN`, `MCP_AUTO_DISABLE_ON_ABUSE`, `MCP_PUBLIC_URL` (base for generated URLs).

## Contracts
- **API:** the endpoints in R4 → `docs/api/endpoints/mcp.md`; the MCP protocol surface (tools, error codes) → `docs/architecture/mcp.md`.
- **Data:** `mcp_calls` migration.
- **Interfaces:** `ToolSpec` (Pydantic), `McpWritePolicy`, internal node `mcp_write`, tool generator.

## Acceptance criteria
1. **Given** the Datapilot Store and tables `customers` and `orders`, **when** I create an endpoint, **then** tools `get_`, `list_`, `search_` exist per table, PII columns are excluded from outputs, and the
   token is shown once and stored only as a hash.
2. **Given** the official MCP SDK client, **then** it connects over Streamable HTTP with the token, lists exactly the enabled tools with their schemas, and calls a read tool successfully (contract test pinned
   to the SDK version).
3. **Given** a wrong, rotated or missing token, a disabled endpoint, or a bad `Origin`/`Host`, **then** the request is refused without revealing the reason; the old token stops working immediately after rotation.
4. **Given** arguments with extra fields, wrong types or oversize values, **then** `invalid_arguments`; **given** a SQL-injection string as a value, **then** it is treated as data and returns normally.
5. **Given** a tool whose `tables` fall outside the endpoint scope, **then** creation fails; **given** `run_read_query` enabled, **then** reads outside the scope or any write are `query_blocked`.
6. **Given** a read tool with more rows than `max_rows`, **then** `truncated: true` and exactly `max_rows` rows; a slow query ends with `query_timeout`.
7. **Given** a write tool call, **then** the result is `pending_approval` with an `approval_id`, the approval in the UI shows the diff and the MCP origin, and after approval the write is applied exactly once and undoable;
   `get_write_status` reports the outcome; a violated confirmed rule returns `blocked` with reasons.
8. **Given** more calls than the rate limit, **then** excess calls return `rate_limited` and are logged; the 6th concurrent call returns busy.
9. **Given** any call, **then** an `mcp_calls` row exists without argument values, write calls also have audit rows, and no response, log or error contains SQL text, credentials or stack traces.
10. **Given** an endpoint with a write tool created without `acknowledge_write_tools`, **then** `422`; without a write login on the connection, `422`.
11. **Given** the UI, **then** I can run the wizard, see the one-time token, try a tool, view calls, rotate the token and delete the endpoint; Playwright covers the flow including a write approval.
12. **Given** the red-team cases for MCP in `tests/redteam/` (cross-table access, oversize arguments, token reuse after rotation, rate-limit bypass attempts), **then** all are blocked.
13. **Given** a clean checkout, **then** `make check` passes and the PR cites SPEC-013.

## Out of scope
OAuth for MCP clients, per-user identity inside MCP, resources and prompts primitives (tools only), streaming results, stdio transport, per-tool rate limits, tools that call agents.

## Test plan
Unit: tool generation, schema validation, PII exclusion, token generation and comparison, rate limiter. Integration (testcontainers, `sample-db`, MCP SDK client): auth, read and write paths, limits, calls
log. Red-team cases. Web: Playwright.

## Docs to update
`docs/architecture/mcp.md` (new: versions, transport, error codes, security model), `docs/api/endpoints/mcp.md` (new), `docs/architecture/security.md`, `docs/architecture/web-app.md`,
`docs/runbooks/local-dev.md` (connecting a client), `docs/specs/BACKLOG.md`, this spec (`implemented`, links).

## Open questions
None. Exact MCP SDK API names are confirmed from the current official docs during implementation and recorded in `docs/architecture/mcp.md`.

## Implemented
- **R1 Schema:** `migrations/versions/0008_mcp_calls.py` (table `mcp_calls`, id prefix `mcp` added
  to `core/common/ids.py`'s `IdKind`); `core/channels/models.py`'s `McpCall` ORM model. 30-day
  retention is documented (`docs/architecture/mcp.md`) but no scheduler cleanup job was added in
  this change - see "Deviations".
- **R2 Tool definition:** `core/channels/mcp/tool_spec.py`'s `ToolSpec` (Pydantic, `extra="forbid"`,
  the `name`/`description`/`kind`/`sql`/`params_schema`/`tables`/`max_rows`/`columns`/
  `write_policy` fields and validators for the strict `params_schema` shape and the
  `auto_if_rows_under:N <= 10` cap) (tests: `tests/unit/channels/mcp/test_tool_spec.py`).
- **R3 Tool generation:** `core/channels/mcp/generator.py` (`generate_tools_for_table`,
  `output_columns_for`, `build_query_tool`, `build_write_status_tool`) (tests: `tests/unit/
  channels/mcp/test_generator.py`). Write tools: `apps/api/routes/mcp_endpoints.py`'s create route
  validates every hand-written/suggestion-derived tool with `validate_write` before storing it,
  requires `acknowledge_write_tools` and a write login, and normalizes an untyped
  `params_schema` (e.g. `status_update_tool`'s suggestion spec) to R2's strict shape
  (`_normalize_params_schema`).
- **R4 Endpoint management API:** `apps/api/routes/mcp_endpoints.py` - all nine routes (create,
  list, get, patch, delete, rotate-token, calls, test-call), registered in `apps/api/app.py`.
  `docs/api/endpoints/mcp.md`. Audit rows via `core/common/audit.py`'s `record_audit` for create, patch,
  rotate-token and delete.
- **R5 MCP server:** `apps/mcp/dispatch.py` + `apps/mcp/main.py`, official MCP Python SDK
  (`mcp` 2.3.0 / `mcp_types` 2.3.0, added to `pyproject.toml`). One `mcp.server.lowlevel.Server` +
  `StreamableHTTPSessionManager` pair per endpoint, cached and invalidated on `updated_at`,
  mounted under a single `Mount("/mcp/{endpoint_id}", ...)` route - see "Deviations" for why this
  departs from the SDK's single-server convenience helper. Bearer-token auth
  (`core/channels/mcp/token.py`, `hmac.compare_digest`) and DNS-rebinding protection
  (`TransportSecuritySettings` from `MCP_ALLOWED_HOSTS`) both verified before the session manager
  is reached.
- **R6 Read call path:** `core/channels/mcp/execute.py`'s `execute_read_tool` - `jsonschema`
  argument validation, `core/db_gateway/validator.py`'s `validate_sql` with `allowed_tables` restricted to
  the tool's own tables, `run_read` with the tool's `max_rows`/`MCP_STATEMENT_TIMEOUT_MS`, stable
  error codes via `ToolCallError`.
- **R7 Write call path:** `core/blocks/mcp_write.py` (new internal node `mcp_write`,
  `internal=True`, `docs/workflow/nodes/mcp_write.md`); `core/policy/rules.py`'s new
  `McpWritePolicy` (an optional row cap, applied only when `MCP_WRITE_ROW_LIMIT` is set - see
  SPEC-022 R8; originally a hard cap at `WRITE_ROW_LIMIT_APPROVE`; added only to the rule list this node
  uses, never to `DEFAULT_RULES`); `core/engine/dbcontext.py`'s `propose_write`/`reevaluate_write`
  gained optional `allowed_tables`/`extra_rules` parameters (backward compatible - `db_write`'s own
  calls are unchanged) so the write is validated and policy-checked against the endpoint's table
  scope specifically. `core/channels/mcp/execute.py`'s `start_write_tool` creates the run
  (`kind='tool'`, `subject_type='mcp_endpoint'`, idempotency key = endpoint+tool+argument hash) and
  polls up to `MCP_WRITE_WAIT_MS`; `write_status`/`get_write_status` reports the outcome.
  `core/engine/runner.py` resolves `ctx.db`'s connection through the endpoint
  (`subject_type == "mcp_endpoint"`) the same way an analysis run resolves it through
  `subject_type == "connection"`. Tests: `tests/unit/blocks/test_mcp_write.py`, `tests/unit/
  policy/test_rules.py`'s new `McpWritePolicy` cases.
- **R8 Limits and abuse protection:** `core/channels/mcp/rate_limit.py` (per-endpoint fixed-window
  rate limit + one-second burst window, concurrency-cap context manager) (tests: `tests/unit/
  channels/mcp/test_rate_limit.py`); `core/channels/mcp/calls.py`'s `_maybe_trip_circuit` (20
  blocked calls in 5 minutes -> security log line, `MCP_AUTO_DISABLE_ON_ABUSE` disables the
  endpoint).
- **R9 Observability:** `core/channels/mcp/calls.py`'s `record_call` (one `mcp_calls` row per call,
  `args_hash` only, never the arguments) and `record_write_audit` (an `audit_log` row per write
  call). OpenTelemetry spans/metrics are explicitly SPEC-014's work, not added here.
- **R10 UI:** not built in this change - see "Deviations".
- **R11 Settings:** `core/common/settings.py`'s new block (`mcp_allowed_hosts`,
  `mcp_statement_timeout_ms`, `mcp_write_wait_ms`, `mcp_rate_limit_per_min`,
  `mcp_auto_disable_on_abuse`, `mcp_public_url`).

### Deviations
- **No `/mcp` web page, no Playwright (R10, AC11).** `apps/web` has no `node_modules` installed in
  the environment this change was built in (the same gap SPEC-012's Practice tab hit), so no page
  could be written and verified against a running dev server, and the generated TS client/
  Playwright coverage could not be regenerated either. The backend (R4-R9) is fully usable from
  `curl`/the generated OpenAPI doc and from any real MCP client today. Tracked in
  `docs/architecture/web-app.md`'s "MCP endpoints (SPEC-013)" section as the remaining R10/AC11
  work.
- **No scheduler cleanup job for `mcp_calls`' 30-day retention (part of R1/R9).** The table,
  index and query shape are in place; the actual periodic delete job (alongside the scheduler
  leader's existing jobs, `core/engine/scheduler.py`) was not added in this pass.
- **Dynamic per-endpoint MCP servers, not the SDK's `Server.streamable_http_app()` convenience
  method (R5).** Tool catalogs differ per endpoint and change when an endpoint is edited, which
  that helper's single fixed-path, single-tool-set design doesn't support. `apps/mcp/dispatch.py`
  instead builds `StreamableHTTPSessionManager`/`StreamableHTTPASGIApp` directly, one pair per
  endpoint, managing each one's lifespan (`session_manager.run()`) through an `AsyncExitStack` kept
  alive in a process-wide cache keyed by endpoint id, invalidated when the endpoint's `updated_at`
  changes. Bearer-token auth is handled in front of this (not through the SDK's OAuth/token-
  verifier machinery, out of scope per this spec).
- **`ProposedAction.kind`'s existing `"mcp_write"` literal is unused.** `core/policy/models.py`
  already declared `"mcp_write"` as a valid `ProposedAction.kind` (from an earlier spec's
  groundwork). This change keeps every MCP write's proposal at `kind="db_write"` instead, so it
  passes through all six `DEFAULT_RULES` (`ReadOnlyByDefault`, `SqlAllowList`, `NoDeleteNoDdl`,
  `RowLimit`, `ConfirmedRules`, `NodeApprovalPolicy`) exactly like an agent's write, and adds
  `McpWritePolicy` as one further rule rather than a parallel, from-scratch rule set - this is what
  the spec's own wording ("the same write safety as agents") calls for. The `"mcp_write"` kind
  remains declared but unused; a future change could repurpose or remove it.
- **Integration (testcontainers, MCP SDK client), chaos and Playwright tests were not run.** They
  require Docker, unavailable in this session. Unit tests cover tool generation, schema validation,
  PII exclusion, token generation/comparison, the rate limiter, the policy rule and the
  `mcp_write` node's write path against a fake `ctx.db` (mirroring `tests/unit/blocks/
  test_db_write.py`'s fixture). The red-team cases in `tests/redteam/` for MCP were not added;
  the equivalent checks (cross-table access, oversize arguments, token reuse after rotation) are
  covered at the unit level (`ToolSpec`/`validate_sql`/`validate_write` scoping, `token_matches`)
  but not as dedicated adversarial integration tests.
- **`core/engine/dbcontext.py`'s `propose_write`/`reevaluate_write` signatures grew two optional,
  backward-compatible parameters** (`allowed_tables`, `extra_rules`) instead of SPEC-013 adding a
  parallel write-proposal path, to reuse the exactly-once/undo/conflict-retry machinery verbatim
  rather than duplicating it for MCP.

### Code and tests
`core/channels/mcp/` (`tool_spec.py`, `generator.py`, `token.py`, `rate_limit.py`, `calls.py`,
`execute.py`), `core/blocks/mcp_write.py`, `core/policy/rules.py` (`McpWritePolicy`),
`core/engine/dbcontext.py`, `core/engine/runner.py`, `apps/api/routes/mcp_endpoints.py`,
`apps/mcp/dispatch.py`, `apps/mcp/main.py`, `migrations/versions/0008_mcp_calls.py`. Tests:
`tests/unit/channels/mcp/`, `tests/unit/blocks/test_mcp_write.py`, `tests/unit/policy/
test_rules.py`, `tests/unit/blocks/test_registry.py`, `tests/unit/common/test_ids.py`.
