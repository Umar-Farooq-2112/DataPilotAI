---
status: implemented
owner: core/channels
last_reviewed: 2026-12-03
purpose: The MCP endpoint management API (SPEC-013 R4) - create/list/get/patch/delete, token rotation, the calls log and the test-call console - plus SPEC-017's prompt-driven tool drafting and SPEC-019's tool-call webhooks.
---
# MCP endpoints API

Every route below is served by `apps/api` under `require_admin` (`apps/api/routes/mcp_endpoints.py`);
the actual MCP protocol surface (the Streamable HTTP server real clients connect to) is documented
separately in `docs/architecture/mcp.md`, not here (this file is the management/admin API only).
Every route accepts the standard `Idempotency-Key` header for `POST`s per `docs/api/README.md`.
Audit rows (`audit_log`) are written for create, patch, rotate-token and delete. `draft-tools`
(SPEC-017) is the one exception: it writes nothing and has no audit row (see below).

## POST /v1/mcp-endpoints

**Purpose:** create an MCP endpoint for a connection and a chosen set of tables: generates the
default `get_/list_/search_` tools per table (R3), optionally adds the opt-in `run_read_query`
tool and any hand-written or suggestion-derived write tools, and returns a one-time bearer token.
**Auth:** admin session.
**Idempotency:** `Idempotency-Key` header, per `docs/api/README.md`.
**Side effects:** writes a `channel_endpoints` row (`type='mcp'`); writes an `audit_log` row
(`mcp_endpoint.create`); may trigger a schema snapshot if the connection has none yet.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | connection_id | string | yes | existing connection id | The connection to expose tools for. |
| body | name | string | yes | 1-100 chars | Display name for the endpoint. |
| body | tables | string[] | yes | at least 1, each a `schema.table` in the connection's schema | Tables in scope; every generated tool is restricted to these. |
| body | tools | object[] | no | see `ToolIn` below | Hand-written or suggestion-derived write tools. |
| body | include_query_tool | boolean | no | default false | Adds the opt-in `run_read_query` tool, scoped to `tables`. |
| body | acknowledge_write_tools | boolean | no | default false | Required `true` when `tools` is non-empty. |
| body | acknowledge_delete_tools | boolean | no | default unset (false) | Required `true` when any tool deletes rows (SPEC-022 R8). |
| body | rate_limit_per_min | integer | no | 1-6000 | Overrides `MCP_RATE_LIMIT_PER_MIN` for this endpoint. |

Each entry in `tools` (`ToolIn`):
| Field | Type | Required | Description |
| --- | --- | --- | --- |
| name | string | yes | `^[a-z][a-z0-9_]{0,63}$`, unique per endpoint. |
| description | string | yes | Shown to the MCP client and in the UI. |
| kind | string | no | `"read"` or `"write"`, default `"write"` (SPEC-017 R4; omitting it keeps every existing caller's behavior unchanged). |
| sql | string | one of `sql`/`steps` | A single parameterized statement: a `SELECT` for `kind: "read"` (checked by `validate_sql`), or an `UPDATE`/`INSERT`/`DELETE` for `kind: "write"` (checked by `validate_write_tool`). Default empty. |
| steps | object[] | one of `sql`/`steps` | SPEC-022: an ordered list of 2 or more write statements run as one tool, each `{sql, refs}`. `refs` maps a placeholder name to `{step, column}`, a primary-key value returned by an earlier statement (`step` is 1-based and must be earlier). At most `MCP_MAX_WRITE_STEPS` (default 20). Write tools only. |
| params_schema | object | no | JSON Schema; tightened server-side (R2) if untyped. |
| columns | string[] | no | Explicit output columns. |
| write_policy | string | no | `auto`, `always` or `auto_if_rows_under:N` (N >= 1), default `always`; ignored for a `"read"` tool. `auto` applies without approval. |

A `"read"` entry in `tools` never needs `acknowledge_write_tools` or a write login on the
connection; those are only required when at least one entry is `kind: "write"` (unchanged from
before SPEC-017, since every entry defaulted to a write tool then).

Example request:
```json
{"connection_id": "conn_01...", "name": "Support bot", "tables": ["public.orders", "public.customers"],
 "include_query_tool": false, "acknowledge_write_tools": false}
```

### Response `201`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `ep_...`. |
| connection_id | string | yes | Echoes the request. |
| name | string | yes | Echoes the request. |
| enabled | boolean | yes | Always `true` on creation. |
| url | string | yes | `{MCP_PUBLIC_URL}/mcp/{id}`, the Streamable HTTP URL a client connects to. |
| rate_limit_per_min | integer | yes | Effective rate limit. |
| read_tool_count | integer | yes | Count of generated/opt-in read tools. |
| write_tool_count | integer | yes | Count of write tools (plus the auto-added `get_write_status`). |
| created_at | string (ISO 8601) | yes | — |
| webhook | object \| null | yes | SPEC-019: the endpoint-level webhook, if set. Always `null` on creation (set afterwards via `PUT .../webhook`). |
| tools | object[] | yes | Every generated and hand-written tool (`ToolOut`, below), for review. |
| token | string | yes | `dp_mcp_...`, shown **only** in this response; stored only as a sha256 hash. |

Each entry in `tools` (`ToolOut`):
| Field | Type | Description |
| --- | --- | --- |
| name | string | — |
| description | string | — |
| kind | string | `read` or `write`. |
| tables | string[] | Tables this tool may touch. |
| max_rows | integer | Row cap for a read tool. |
| columns | string[] | Output columns (PII and secret-named columns excluded by default). |
| write_policy | string | `auto`, `always` or `auto_if_rows_under:N`. |
| enabled | boolean | Toggle state. |
| params_schema | object | The tool's JSON Schema. |
| sql | string | The tool's parameterized statement (or a sentinel for `run_read_query`/`get_write_status`). |
| steps | object[] | The statements of a multi-statement tool (`[]` for a single-`sql` tool), each `{sql, refs}`. |
| effects | object \| null | SPEC-022 R4, computed at creation for write tools: `kinds` (`insert`/`update`/`delete`), `tables_written`, `multi_statement`, `multi_row`and `cascades_to` (tables a delete cascades into). Null for read tools. |
| warnings | string[] | e.g. "no knowledge map: PII detection did not run". |
| webhook | object \| null | SPEC-019: this tool's own webhook, if set (`{url, enabled, has_secret, body_template}`). |

Example response (token shown only here):
```json
{"id": "ep_01...", "connection_id": "conn_01...", "name": "Support bot", "enabled": true,
 "url": "http://localhost:8001/mcp/ep_01...", "rate_limit_per_min": 60,
 "read_tool_count": 6, "write_tool_count": 0, "created_at": "2026-12-01T00:00:00Z",
 "tools": [{"name": "get_orders", "description": "Gets one order by primary key.", "kind": "read",
            "tables": ["public.orders"], "max_rows": 1, "columns": ["order_id", "status"],
            "write_policy": "always", "enabled": true, "params_schema": {}, "sql": "SELECT ...",
            "warnings": []}],
 "token": "dp_mcp_..."}
```

On `422` a malformed body instead gets FastAPI's own `detail` array (one entry per invalid field).

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | `connection_id` does not exist | fix the id |
| 422 | analysis_required | `REQUIRE_CONNECTION_ANALYSIS` is on and the connection has no `succeeded` analysis run, and none is running (never run, or the latest `failed`/`cancelled`) (SPEC-018 R5) | analyze the connection (`POST /v1/connections/{id}/analyze`), then retry |
| 422 | analysis_in_progress | `REQUIRE_CONNECTION_ANALYSIS` is on and the connection's latest analysis run is `queued`/`running`/`waiting_approval` (SPEC-018 R5) | wait for it to finish, then retry |
| 422 | unknown_table | a table in `tables` is not in the connection's schema | fix `tables` |
| 422 | acknowledgment_required | `tools` is non-empty without `acknowledge_write_tools: true` | set the flag |
| 422 | no_write_login | `tools` is non-empty but the connection has no write login | add a write login to the connection first |
| 422 | acknowledgment_required | a tool deletes rows without `acknowledge_delete_tools: true` (message `set acknowledge_delete_tools to add tools that delete rows`) | set the flag |
| 422 | (validator code) | a write tool fails validation; for a multi-statement tool the message starts `statement N:`. Codes: `table_not_allowed`, `no_primary_key`, `unbounded_update`, `unbounded_delete`, `invalid_step_reference` (a ref points at a later statement, a non-primary-key column, or reuses a parameter name), `too_many_steps`, `ambiguous_step_reference` | fix the tool |

### Notes
The token is generated as 32 random bytes, base64url-encoded, prefixed `dp_mcp_`; only its sha256
hash is ever stored (`channel_endpoints.token_hash`).

## GET /v1/mcp-endpoints

**Purpose:** list endpoints (the endpoints list page, R10).
**Auth:** admin session.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
No parameters.

### Response `200`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| endpoints | object[] | yes | Each shaped like the create response, minus `tools` and `token`. |

### Errors
None beyond the standard `401`/`403`.

## GET /v1/mcp-endpoints/{endpoint_id}

**Purpose:** endpoint detail: tools, settings (the endpoint detail page, R10).
**Auth:** admin session.
**Idempotency:** not applicable.
**Side effects:** none.

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |

### Response `200`
Same fields as the create response minus `token`:
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `ep_...`. |
| connection_id | string | yes | — |
| name | string | yes | — |
| enabled | boolean | yes | — |
| url | string | yes | — |
| rate_limit_per_min | integer | yes | — |
| read_tool_count | integer | yes | — |
| write_tool_count | integer | yes | — |
| created_at | string (ISO 8601) | yes | — |
| webhook | object \| null | yes | SPEC-019: the endpoint-level webhook, if set (`url`, `enabled`, `has_secret`, `body_template`) - never the secret itself. |
| tools | object[] | yes | `ToolOut` entries, as in the create response. Each also carries `webhook` (same shape, per-tool). |

On `422` a malformed `endpoint_id` instead gets FastAPI's own `detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` |

## PATCH /v1/mcp-endpoints/{endpoint_id}

**Purpose:** enable/disable the endpoint, edit tool descriptions, toggle tools, change the rate
limit (R10); add, replace or remove tool specs, hand-written or drafted (SPEC-017 R5/R9).
**Auth:** admin session.
**Idempotency:** `Idempotency-Key` header.
**Side effects:** updates the `channel_endpoints` row; writes an `audit_log` row
(`mcp_endpoint.update`).

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |
| body | enabled | boolean | no | Enable or disable the endpoint. |
| body | rate_limit_per_min | integer | no | 1-6000. |
| body | tool_descriptions | object | no | `{tool_name: new_description}`. |
| body | tool_enabled | object | no | `{tool_name: true\|false}`. |
| body | tools | object[] | no | `ToolIn[]` (see `POST /v1/mcp-endpoints` above); each entry upserts by `name` (replaces an existing tool with that name, else appends a new one). |
| body | acknowledge_delete_tools | boolean | no | Required `true` to add a tool in `tools` that deletes rows (SPEC-022 R8); same `422 acknowledgment_required` as create. |
| body | remove_tools | string[] | no | Tool names to drop from this endpoint entirely (SPEC-017 R9). Distinct from `tool_enabled`, which only disables a tool without removing it from the endpoint's scope. Applied before `tools`, so the same request can remove one tool and add/replace another. |

Every entry in `tools` is validated exactly as in `POST /v1/mcp-endpoints` (`validate_sql` for
`kind: "read"`, `validate_write_tool` for `kind: "write"`) - but against this endpoint's own, already-
declared `tables` scope (read from the endpoint row itself, never from the request body). A tool
naming a table outside that scope is rejected with `table_not_allowed`: this endpoint's table
scope can only be widened by creating a new endpoint, never through this route.

A `remove_tools` entry naming a tool that doesn't exist on this endpoint is silently a no-op (not
an error) - the endpoint ends up in the state the caller asked for either way.

### Response `200`
Same fields as `GET /v1/mcp-endpoints/{endpoint_id}`:
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `ep_...`. |
| connection_id | string | yes | — |
| name | string | yes | — |
| enabled | boolean | yes | Reflects `enabled` from the request, if given. |
| url | string | yes | — |
| rate_limit_per_min | integer | yes | Reflects `rate_limit_per_min` from the request, if given. |
| read_tool_count | integer | yes | — |
| write_tool_count | integer | yes | — |
| created_at | string (ISO 8601) | yes | — |
| webhook | object \| null | yes | SPEC-019: the endpoint-level webhook, if set - unaffected by this route (set via `PUT .../webhook`). |
| tools | object[] | yes | Updated per `tool_descriptions`/`tool_enabled`/`tools`, if given. |

On `422` a malformed body field instead gets FastAPI's own `detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` |
| 422 | (validator code) | a `tools` entry's `sql` fails `validate_sql`/`validate_write` (e.g. `table_not_allowed` for a table outside this endpoint's scope) |

## POST /v1/mcp-endpoints/draft-tools

**Purpose:** draft changes to MCP tools from a plain-English prompt (SPEC-017 R1/R9): loads the
connection's schema (and its knowledge map, if analyzed), asks the LLM to add, update or delete
tools, validates each add/update candidate's SQL through the exact same `validate_sql`/
`validate_write` every hand-written tool goes through (repairing an invalid candidate up to
`BUILDER_MAX_REPAIRS` times before giving up on it), checks each delete candidate actually names an
existing tool on `existing_endpoint_id`, and returns the result for review - nothing is created,
changed or removed yet. Apply the reviewed result through the existing `POST /v1/mcp-endpoints`
(for a new endpoint's `tools`) or `PATCH /v1/mcp-endpoints/{id}` (`tools` to add/replace, and
`remove_tools` for anything in `deletions` the reviewer kept, when `existing_endpoint_id` was
given - deleting only makes sense against an existing endpoint).
**Auth:** admin session.
**Idempotency:** not applicable (no side effects; safe to retry).
**Side effects:** none. No database write, no audit row.

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| body | connection_id | string | yes | The connection to draft tools for. |
| body | tables | string[] | no | Restricts drafting to these tables; omit to let the model pick from every table in the connection's schema. |
| body | prompt | string | yes | The plain-English request, e.g. "find overdue orders and a tool to mark one shipped". |
| body | existing_endpoint_id | string | no | An existing endpoint's id: its current tools are given to the model as context, and its own declared `tables` becomes the ceiling candidate tables must stay within (overrides `tables` above). |

### Response `200`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| tools | object[] | yes | `ToolOut` entries (as in the create response) for every add/update candidate that validated, with or without repair. |
| tables_used | string[] | yes | Every table the returned tools actually, provably touch (the validator's own `referenced_tables`, never the model's unverified claim). |
| failed | object[] | yes | `{intent, error}` for every candidate that could not be made to validate within the repair budget, or a delete candidate naming a tool that doesn't exist - never silently dropped. |
| deletions | string[] | yes | Existing tool names the model proposed removing, confirmed to actually exist on `existing_endpoint_id`. Empty when there's no `existing_endpoint_id` (there's nothing to delete on a not-yet-created endpoint). |
| message | string | yes | The model's own plain-English note - set whenever it couldn't fully satisfy the request (out of scope, ambiguous, names a tool that doesn't exist) or has something else worth saying; empty string otherwise. When `tools` and `deletions` are both empty, this is usually more useful than the generic entry in `failed`. |

Example response:
```json
{"tools": [{"name": "find_overdue_orders", "description": "Finds orders overdue for shipment.",
            "kind": "read", "tables": ["public.orders"], "max_rows": 50,
            "columns": ["order_id", "status"], "write_policy": "always", "enabled": true,
            "params_schema": {"type": "object", "properties": {}, "additionalProperties": false,
                               "required": []}, "sql": "SELECT ...", "warnings": []}],
 "tables_used": ["public.orders"], "failed": [], "deletions": [], "message": ""}
```

Example response for "remove this tool: list_categories" on an endpoint that doesn't have one:
```json
{"tools": [], "tables_used": [], "failed": [], "deletions": [],
 "message": "There's no tool named 'list_categories' on this endpoint."}
```

On `422` a malformed body instead gets FastAPI's own `detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | `connection_id` or `existing_endpoint_id` does not resolve for this tenant |
| 422 | analysis_required | `REQUIRE_CONNECTION_ANALYSIS` is on and the connection has no `succeeded` analysis run, and none is running (SPEC-018 R5) |
| 422 | analysis_in_progress | `REQUIRE_CONNECTION_ANALYSIS` is on and the connection's latest analysis run is still `queued`/`running`/`waiting_approval` (SPEC-018 R5) |

### Notes
Every table a candidate tool is validated against is the model's own claimed tables intersected
with the connection's real schema and, when `tables`/`existing_endpoint_id` is given, with that
scope too - the model's claim is only ever used to pick which tables to try, never trusted as
authorization. A candidate naming a table outside the given scope is rejected (and, if it cannot be
repaired to fit, reported in `failed`) rather than ever widening the scope.

## DELETE /v1/mcp-endpoints/{endpoint_id}

**Purpose:** delete the endpoint (and its `mcp_calls` rows, via cascade).
**Auth:** admin session.
**Idempotency:** deleting an already-deleted id returns `404`.
**Side effects:** deletes the `channel_endpoints` row; writes an `audit_log` row
(`mcp_endpoint.delete`).

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |

### Response `204`
No body. On `422` a malformed `endpoint_id` instead gets FastAPI's own `detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` |

## POST /v1/mcp-endpoints/{endpoint_id}/rotate-token

**Purpose:** rotate the bearer token; the old token stops working immediately (R5).
**Auth:** admin session.
**Idempotency:** `Idempotency-Key` header (each call issues a genuinely new token regardless).
**Side effects:** updates `channel_endpoints.token_hash`; writes an `audit_log` row
(`mcp_endpoint.rotate_token`).

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |

### Response `200`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| token | string | yes | The new `dp_mcp_...` token, shown once. |

On `422` a malformed `endpoint_id` instead gets FastAPI's own `detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` |

## PUT /v1/mcp-endpoints/{endpoint_id}/webhook

**Purpose:** set or replace the endpoint-level webhook (SPEC-019 R2): fires for every tool call on
this endpoint, independent of any per-tool webhook.
**Auth:** admin session.
**Side effects:** stores `url`/`body_template`/`enabled` in `channel_endpoints.scope.webhooks.endpoint`;
`secret` is written to the secrets store and never stored or echoed back. Writes an `audit_log` row
(`mcp_endpoint.set_webhook`).

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |
| body | url | string | yes | The webhook's destination URL. |
| body | secret | string | no | The HMAC-signing secret. Omit on an update to keep the existing one - required the first time. |
| body | body_template | string \| null | no | A keyword template (see below); `null`/omitted sends the full default payload. |
| body | enabled | bool | no | Default `true`. |

### Response `200`
The full `McpEndpointDetailOut` (same shape as `GET /v1/mcp-endpoints/{endpoint_id}`), with `webhook`
now set on the endpoint:
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `ep_...`. |
| connection_id | string | yes | — |
| name | string | yes | — |
| enabled | boolean | yes | — |
| url | string | yes | — |
| rate_limit_per_min | integer | yes | — |
| read_tool_count | integer | yes | — |
| write_tool_count | integer | yes | — |
| created_at | string (ISO 8601) | yes | — |
| webhook | object \| null | yes | `{url, enabled, has_secret, body_template}` - never the secret. |
| tools | object[] | yes | `ToolOut` entries, each also carrying `webhook` (same shape, per-tool). |

On `422` a malformed body instead gets FastAPI's own `detail` array (the `secret_required` case
below is this route's own explicit error, not that generic one).

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` |
| 422 | secret_required | `secret` omitted and there is no existing webhook to keep one from |

## DELETE /v1/mcp-endpoints/{endpoint_id}/webhook

Removes the endpoint-level webhook and its stored secret.

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |

### Response `200`
The updated `McpEndpointDetailOut`, same field table as the `PUT` above (`id`, `connection_id`,
`name`, `enabled`, `url`, `rate_limit_per_min`, `read_tool_count`, `write_tool_count`, `created_at`,
`webhook`, `tools`). On `422` a malformed `endpoint_id` instead gets FastAPI's own `detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` |

## PUT /v1/mcp-endpoints/{endpoint_id}/tools/{tool_name}/webhook

Same request body as the endpoint-level `PUT` above (`url`, `secret`, `body_template`, `enabled`),
scoped to one tool - independent of the endpoint-level webhook (both fire, as two separate
deliveries, if both are configured and enabled).

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |
| path | tool_name | string | yes | Must already exist on this endpoint. |
| body | url | string | yes | The webhook's destination URL. |
| body | secret | string | no | The HMAC-signing secret. Omit on an update to keep the existing one - required the first time. |
| body | body_template | string \| null | no | A keyword template (see below); `null`/omitted sends the full default payload. |
| body | enabled | bool | no | Default `true`. |

### Response `200`
The updated `McpEndpointDetailOut`, same field table as the endpoint-level `PUT` above (`id`,
`connection_id`, `name`, `enabled`, `url`, `rate_limit_per_min`, `read_tool_count`,
`write_tool_count`, `created_at`, `webhook`, `tools`) - this tool's entry in `tools[]` now carries
the new `webhook`. On `422` a malformed body instead gets FastAPI's own `detail` array (the
`secret_required` case below is this route's own explicit error, not that generic one).

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` or `tool_name` isn't on this endpoint |
| 422 | secret_required | `secret` omitted and there is no existing webhook to keep one from |

## DELETE /v1/mcp-endpoints/{endpoint_id}/tools/{tool_name}/webhook

Removes that tool's webhook and its stored secret.

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |
| path | tool_name | string | yes | — |

### Response `200`
The updated `McpEndpointDetailOut`, same field table as the `PUT` above (`id`, `connection_id`,
`name`, `enabled`, `url`, `rate_limit_per_min`, `read_tool_count`, `write_tool_count`, `created_at`,
`webhook`, `tools`). On `422` a malformed `endpoint_id`/`tool_name` instead gets FastAPI's own
`detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` or `tool_name` isn't on this endpoint |

### Body template keywords

`{{tool_name}}`, `{{endpoint_id}}`, `{{status}}`, `{{duration_ms}}`, `{{row_count}}`, `{{called_at}}`
substitute as their JSON-encoded scalar value; `{{request}}`/`{{response}}` substitute as raw JSON so
they nest correctly (e.g. `"data": {{response}}`). `response` is already PII-scrubbed - it's built
from the same tool output columns SPEC-013 R3 already excludes PII/secret-named columns from, never
re-filtered here.

### Delivery

A webhook never fires inline from the tool-call path: a real tool call (MCP or the UI's "Try it"
console) enqueues a `tool_webhook_deliveries` row per configured, enabled target, and a dedicated
worker loop claims and delivers it - the same signed-POST, SSRF-protected mechanism (`netguard`,
HMAC-SHA256, `Idempotency-Key`) SPEC-010's notification webhook channel already uses, with 3 attempts
and backoff on timeouts/5xx, never retried on 4xx. A `rate_limited`/`blocked` call (rejected before
the tool ever ran) never enqueues a delivery.

## GET /v1/mcp-endpoints/{endpoint_id}/calls

**Purpose:** the calls log, with cursor pagination (R10).
**Auth:** admin session.
**Idempotency:** not applicable.
**Side effects:** none.

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |
| query | before_id | string | no | Cursor: an `mcp_...` call id from a previous page. |
| query | limit | integer | no | Default 50. |

### Response `200`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| calls | object[] | yes | `McpCallOut` rows, newest first. |
| next_before_id | string \| null | yes | Pass as `before_id` for the next page; `null` at the end. |

Each `calls` entry (`McpCallOut`):
| Field | Type | Description |
| --- | --- | --- |
| id | string | `mcp_...`. |
| tool | string | Tool name. |
| source | string | `mcp` or `ui`. |
| status | string | `ok`, `error`, `blocked`, `rate_limited` or `pending_approval`. |
| duration_ms | integer | — |
| row_count | integer \| null | — |
| error_code | string \| null | — |
| created_at | string (ISO 8601) | — |

On `422` a malformed `endpoint_id`/`limit` value instead gets FastAPI's own `detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` |

## POST /v1/mcp-endpoints/{endpoint_id}/test-call

**Purpose:** the "Try it" panel (R10): runs a tool through exactly the same code path a real MCP
call uses (`core/channels/mcp/execute.py`'s `dispatch_tool_call`), recorded with `source='ui'`.
**Auth:** admin session.
**Idempotency:** a write tool call is still deduplicated by the underlying engine run's
idempotency key (endpoint + tool + argument hash).
**Side effects:** same as a real call: a read runs against the connection; a write may start an
engine run, create an approval, and (once approved) apply and record the write in the internal `undo_log` table. Writes an
`mcp_calls` row.

### Request
| Where | Name | Type | Required | Description |
| --- | --- | --- | --- | --- |
| path | endpoint_id | string | yes | `ep_...`. |
| body | tool | string | yes | The tool name. |
| body | arguments | object | no | The tool's arguments, validated against its `params_schema`. |

### Response `200`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| status | string | yes | `ok`, `error`, `blocked`, `rate_limited`, `pending_approval` or `processing`. |
| rows | array[] \| null | no | Read tool result rows. |
| columns | string[] \| null | no | Read tool result columns. |
| row_count | integer \| null | no | — |
| truncated | boolean \| null | no | — |
| run_id | string \| null | no | The write tool's engine run id. |
| approval_id | string \| null | no | Set when `status` is `pending_approval`. |
| affected_rows | integer \| null | no | Set once a write applies. |
| message | string \| null | no | Human-readable detail (blocked reasons, timeout notice). |
| error_code | string \| null | no | One of R6's stable error codes. |
| steps | object[] \| null | no | SPEC-022: per-statement results of a multi-statement tool, each `{index, node_id, status, affected_rows}`; absent for a single-statement tool. Also returned in a blocked or failed MCP call's `structured_content`, so a client can see which statements applied. |
| duration_ms | integer | yes | — |

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` or `tool` |

### Notes
`test-call` never leaks SQL text, credentials or stack traces in its response, matching the real
MCP call path (R6/R9).
