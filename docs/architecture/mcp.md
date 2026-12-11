---
status: implemented
owner: core/channels
last_reviewed: 2026-12-01
purpose: The MCP protocol surface (SPEC-013) - SDK/spec versions, transport, tool catalog, error codes and the security model.
---
# MCP channel

SPEC-013 exposes scoped, typed database tools to MCP clients (Claude, Cursor, chatbots). This doc
is the MCP *protocol* surface - the server real clients connect to. The admin management API
(create/list/patch/delete an endpoint, rotate its token, view its calls log, try a tool, and -
SPEC-017 - draft tools from a plain-English prompt) is `docs/api/endpoints/mcp.md`.

SPEC-017's draft path (`POST /v1/mcp-endpoints/draft-tools`, `core/channels/mcp/synthesize.py`)
only ever *proposes* `ToolSpec`s for review; nothing on this page changes. A drafted tool reaches
a real endpoint - and this page's transport, auth and call-dispatch - only once it is accepted
through the unchanged `POST /v1/mcp-endpoints` or `PATCH /v1/mcp-endpoints/{id}`, at which point it
runs through the exact same read/write call paths as any hand-written or per-table-generated tool.

## Versions

- **MCP SDK:** the official Python SDK, package `mcp` 2.3.0 (types package `mcp_types` 2.3.0),
  pinned in `pyproject.toml` (`mcp>=1.9.0`, resolved to `2.3.0` at the time this spec was
  implemented). Record the exact installed version with `uv run python -c "import importlib.metadata as m; print(m.version('mcp'))"`.
- **MCP protocol:** the modern per-request-envelope era the SDK's `mcp.server.lowlevel.Server`
  negotiates automatically; this build declares only the `tools` capability (no `resources` or
  `prompts`, per the spec's Out of scope).

## Transport

Streamable HTTP, one endpoint per MCP endpoint, at `{MCP_PUBLIC_URL}/mcp/{endpoint_id}`. The
process is `apps/mcp` (`apps/mcp/main.py`, `uvicorn apps.mcp.main:app`), separate from `apps/api`.

Per-endpoint tool catalogs rule out a single static server for the whole process: instead
`apps/mcp/dispatch.py` builds one `mcp.server.lowlevel.Server` + `StreamableHTTPSessionManager`
pair per endpoint, cached by `endpoint_id` and rebuilt only when the endpoint's tools actually
change (`updated_at` changes) - rebuilding on every request would drop a client's session state.
A single Starlette `Mount("/mcp/{endpoint_id}", ...)` route dispatches by path.

stdio transport, SSE-only transport and resources/prompts primitives are out of scope (per the
spec); only tools, over Streamable HTTP, are served.

## Authentication and transport security (R5)

- `Authorization: Bearer dp_mcp_<token>` - the token is 32 random bytes, base64url-encoded,
  prefixed `dp_mcp_` (`core/channels/mcp/token.py`).
- Stored only as a sha256 hex digest (`channel_endpoints.token_hash`); compared with
  `hmac.compare_digest` (constant time).
- A disabled endpoint or a wrong/rotated token both return `401` with the same generic body -
  never revealing which. This check runs before the session manager is even built, in
  `apps/mcp/dispatch.py`'s `mcp_endpoint_app`.
- `Origin`/`Host` validation (DNS-rebinding protection) is delegated to the MCP SDK's own
  `TransportSecuritySettings`, built from `MCP_ALLOWED_HOSTS` (a comma-separated host list;
  `localhost,127.0.0.1` in local dev).
- Rotating a token (`POST /v1/mcp-endpoints/{id}/rotate-token`) immediately invalidates the old
  one: only the current `token_hash` is ever checked.

## Tool catalog (R2/R3)

A `ToolSpec` (`core/channels/mcp/tool_spec.py`) is never free-form SQL: `name`, `description`,
`kind` (`read`/`write`), a single parameterized `sql` statement, a strict `params_schema`
(`additionalProperties: false`, typed/bounded properties), the `tables` it may touch, `max_rows`
(read tools), explicit output `columns`, and (write tools) `write_policy`.

Defaults are generated per selected table (`core/channels/mcp/generator.py`, SPEC-013 R3):
`get_<table>` by primary key, `list_<table>` with up to 5 id/categorical filters, `search_<table>`
on up to 3 text columns. Output columns exclude anything the knowledge map marks `pii: true` and
anything whose name matches `password|token|secret|api_key`, regardless of the knowledge map.
Two special tools are not per-table templates: the opt-in `run_read_query` (ad hoc read-only SQL,
still validated and scoped to the endpoint's tables) and `get_write_status` (reads an engine run's
status), generated whenever the endpoint has a write tool.

`Server.on_list_tools` returns only the endpoint's *enabled* tools, each with its `params_schema`
as the MCP tool's `inputSchema`; a call to an unknown or disabled tool returns a protocol-level
tool error, never a 500.

## Read call path (R6)

Arguments are validated against `params_schema` with `jsonschema` (extra/oversize/mistyped
arguments -> `invalid_arguments`) before anything touches the database. The bound statement then
goes through `core/db_gateway/validator.py`'s `validate_sql`, with `allowed_tables` restricted to
the tool's own `tables` (never the connection's whole schema) - the same validator the query
console and `db_read` node use. `run_read` applies the tool's `max_rows`,
`MCP_STATEMENT_TIMEOUT_MS` and the connection's plan-cost cap; a result over `max_rows` is
truncated (`truncated: true`), never silently returned in full.

## Write call path (R7)

A write tool call creates an internal engine run (`kind='tool'`, `subject_type='mcp_endpoint'`,
one `mcp_write` step - see `docs/workflow/nodes/mcp_write.md`), with an idempotency key derived
from the endpoint, tool and argument hash (so a client's retried call never applies twice). The
caller (`core/channels/mcp/execute.py`'s `start_write_tool`) polls the run for up to
`MCP_WRITE_WAIT_MS` and returns one of:

- `{status: "applied", affected_rows, run_id}` - the write went through and is undoable.
- `{status: "pending_approval", approval_id, run_id, message}` - a human must approve in the
  Datapilot UI, which shows the MCP endpoint and tool as the write's origin.
- `{status: "blocked", reasons}` - a confirmed rule or a policy rule rejected it. MCP writes use
  `MCP_WRITE_RULES` (`core/policy/rules.py`), not `DEFAULT_RULES`: DELETE is allowed (with a `WHERE`),
  there is no platform `RowLimit`, and `McpWritePolicy` caps rows only when `MCP_WRITE_ROW_LIMIT` is set
  (unset = no cap). A multi-statement tool runs as chained `write_1..write_N` steps in one run, each
  checked on its own, not atomically (SPEC-022, ADR-020); the result adds a per-statement `steps` list.
- `{status: "processing", run_id}` - still running after the wait budget; call the generated
  `get_write_status` tool with `run_id`.

## Limits and abuse protection (R8)

Per-endpoint token bucket in Redis (`core/channels/mcp/rate_limit.py`): `rate_limit_per_min`
(default `MCP_RATE_LIMIT_PER_MIN`, 60) plus a one-second burst window (20). A concurrency cap of 5
in-flight calls per endpoint; the 6th concurrent call is rejected rather than queued. Both
exceedances record `rate_limited` and never reach tool execution. 20 `blocked` calls from one
endpoint within 5 minutes logs a security event and, when `MCP_AUTO_DISABLE_ON_ABUSE` is set,
disables the endpoint (`core/channels/mcp/calls.py`).

## Error codes (R6)

Every tool error maps to one of these stable codes, returned as MCP tool errors (never an
exception, SQL text, connection detail or stack trace):

| Code | Meaning |
| --- | --- |
| `invalid_arguments` | Arguments failed `params_schema` validation. |
| `query_blocked` | The DB gateway validator rejected the statement (wrong table, bad shape, …). |
| `query_timeout` | The statement did not finish within `MCP_STATEMENT_TIMEOUT_MS`. |
| `rate_limited` | The per-minute/burst limit or the concurrency cap was hit. |
| `internal_error` | Anything else (e.g. the connection pool timed out). |

## Observability (R9)

Every call - read or write, from an MCP client (`source='mcp'`) or the admin "Try it" panel
(`source='ui'`) - writes one `mcp_calls` row: `endpoint_id`, `tool`, `source`, `status`,
`duration_ms`, `row_count`, `error_code`, `args_hash` (a sha256 of the arguments - the arguments
themselves are never stored), `created_at`. A write call also writes an `audit_log` row. 30-day
retention is enforced by a cleanup job in the scheduler leader. Spans and metrics are wired in
SPEC-014.

## Tool-call webhooks (SPEC-019)

A real tool call (not a `rate_limited`/`blocked` rejection before execution) can fire a webhook,
configured per tool and/or for the whole endpoint (`core/channels/mcp/webhooks.py`). Nothing here
touches the request/response path above: after `record_call` writes its `mcp_calls` row, `enqueue_
deliveries` inserts 0-2 `tool_webhook_deliveries` rows (one `INSERT`, no network call) and returns
immediately - a slow or dead webhook never adds latency to the tool call. A dedicated worker loop
(`apps/worker/main.py`'s `webhook_delivery_loop`/`webhook_reaper_loop`) claims pending rows (`FOR
UPDATE SKIP LOCKED`, leased like `core/engine/runner.py`'s step queue) and delivers them through
`core/notifications/webhook.py`'s `deliver_signed_webhook` - the same SSRF-protected (`netguard`),
HMAC-signed POST SPEC-010's notification webhook channel uses, 3 attempts with backoff, never
retried on a 4xx. The body is a user-authored keyword template (`{{tool_name}}`, `{{response}}`,
etc. - see `docs/api/endpoints/mcp.md`) or, if none is set, the full payload as JSON; `response` is
already PII-scrubbed since it's built from the tool's own output columns (R3 above already excludes
PII/secret-named columns there).

## Out of scope

OAuth for MCP clients, per-user identity inside MCP, the `resources`/`prompts` primitives,
streaming results, stdio transport, per-tool rate limits, tools that call agents.
