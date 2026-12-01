---
status: implemented
owner: core/channels
last_reviewed: 2026-12-01
purpose: The MCP endpoint management API (SPEC-013 R4) - create/list/get/patch/delete, token rotation, the calls log and the test-call console.
---
# MCP endpoints API

Every route below is served by `apps/api` under `require_admin` (`apps/api/routes/mcp_endpoints.py`);
the actual MCP protocol surface (the Streamable HTTP server real clients connect to) is documented
separately in `docs/architecture/mcp.md`, not here (this file is the management/admin API only).
Every route accepts the standard `Idempotency-Key` header for `POST`s per `docs/api/README.md`.
Audit rows (`audit_log`) are written for create, patch, rotate-token and delete.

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
| body | rate_limit_per_min | integer | no | 1-6000 | Overrides `MCP_RATE_LIMIT_PER_MIN` for this endpoint. |

Each entry in `tools` (`ToolIn`):
| Field | Type | Required | Description |
| --- | --- | --- | --- |
| name | string | yes | `^[a-z][a-z0-9_]{0,63}$`, unique per endpoint. |
| description | string | yes | Shown to the MCP client and in the UI. |
| sql | string | yes | A single parameterized `UPDATE`/`INSERT`, checked by `validate_write`. |
| params_schema | object | no | JSON Schema; tightened server-side (R2) if untyped. |
| columns | string[] | no | Explicit output columns. |
| write_policy | string | no | `always` or `auto_if_rows_under:N` (N <= 10), default `always`. |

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
| write_policy | string | `always` or `auto_if_rows_under:N`. |
| enabled | boolean | Toggle state. |
| params_schema | object | The tool's JSON Schema. |
| sql | string | The tool's parameterized statement (or a sentinel for `run_read_query`/`get_write_status`). |
| warnings | string[] | e.g. "no knowledge map: PII detection did not run". |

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
| 422 | unknown_table | a table in `tables` is not in the connection's schema | fix `tables` |
| 422 | acknowledgment_required | `tools` is non-empty without `acknowledge_write_tools: true` | set the flag |
| 422 | no_write_login | `tools` is non-empty but the connection has no write login | add a write login to the connection first |
| 422 | (validator code) | a write tool's `sql` fails `validate_write` (e.g. `table_not_allowed`, `no_primary_key`, `unbounded_update`) | fix the tool's SQL |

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
| tools | object[] | yes | `ToolOut` entries, as in the create response. |

On `422` a malformed `endpoint_id` instead gets FastAPI's own `detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` |

## PATCH /v1/mcp-endpoints/{endpoint_id}

**Purpose:** enable/disable the endpoint, edit tool descriptions, toggle tools, change the rate
limit (R10).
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
| tools | object[] | yes | Updated per `tool_descriptions`/`tool_enabled`, if given. |

On `422` a malformed body field instead gets FastAPI's own `detail` array.

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` |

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
engine run, create an approval, and (once approved) apply and write to `undo_log`. Writes an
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
| duration_ms | integer | yes | — |

### Errors
| HTTP | code | When |
| --- | --- | --- |
| 404 | not_found | unknown `endpoint_id` or `tool` |

### Notes
`test-call` never leaks SQL text, credentials or stack traces in its response, matching the real
MCP call path (R6/R9).
