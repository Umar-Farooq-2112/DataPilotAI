---
status: implemented
owner: core/builder
last_reviewed: 2026-11-30
purpose: Suggestion generation, listing, dismissal and build (SPEC-011 R2/R4/R6).
---
# Suggestions API

All routes require an admin session (`require_admin`). Every route also carries FastAPI's own
request-validation `422`, whose envelope's `detail`/`details` fields are the same shape as every
other endpoint's; it is not repeated per route below.

## POST /v1/suggestions/refresh

**Purpose:** starts a durable suggestion-generation run (`kind=suggest`) for a connection: every
template applies, scores and (re)writes suggestions, replacing the connection's previous `new`
suggestions (`built`/`dismissed` ones are kept).
**Auth:** admin session. **Idempotency:** one refresh per connection at a time; a second call while
one is queued/running/waiting on approval returns `409`. **Side effects:** starts an engine run.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | connection_id | string | yes | — | — |

### Response 202 (`RunStartedOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| run_id | string | yes | The started run's id (`run_...`). |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| Code | Status | When |
| --- | --- | --- |
| not_found | 404 | No connection with that id. |
| conflict | 409 | A refresh is already queued, running or waiting on approval for this connection. |

## GET /v1/suggestions

**Purpose:** filterable list of suggestions, sorted by `score` descending.
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| query | connection_id | string | no | — | — |
| query | kind | string | no | `agent` \| `mcp_tool` \| `workflow` | — |
| query | status | string | no | `new` \| `built` \| `dismissed` | — |
| query | limit | integer | no | 1-200, default 100 | — |

### Response 200 (`SuggestionOut[]`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | — |
| connection_id | string | yes | — |
| kind | string | yes | `agent` \| `mcp_tool` \| `workflow` |
| title | string | yes | — |
| description | string (nullable) | yes | — |
| rationale | string (nullable) | yes | — |
| status | string | yes | `new` \| `built` \| `dismissed` |
| template_id | string (nullable) | yes | `null` for an LLM-proposed free-form suggestion (R5). |
| score | number (nullable) | yes | `impact x confidence x feasibility`, each also under `evidence`. |
| evidence | object | yes | The structured numbers behind the suggestion, plus `impact`/`confidence`/`feasibility`. |
| spec | object (nullable) | yes | The generated workflow definition or MCP tool definition. |
| generated_by | string (nullable) | yes | `template` \| `llm`. |
| built_agent_id | string (nullable) | yes | Set once built, for `agent`/`workflow` kinds. |
| knowledge_item_ids | string[] | yes | The knowledge items this suggestion's evidence drew on. |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
None beyond the standard envelope for malformed requests.

## GET /v1/suggestions/{suggestion_id}

**Purpose:** one suggestion's detail (same shape as the list route's entries).
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | suggestion_id | string | yes | — | — |

### Response 200 (`SuggestionOut`)
Same shape as `GET /v1/suggestions`'s entries: `id`, `connection_id`, `kind`, `title`,
`description`, `rationale`, `status`, `template_id`, `score`, `evidence`, `spec`, `generated_by`,
`built_agent_id`, `knowledge_item_ids`.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| Code | Status | When |
| --- | --- | --- |
| not_found | 404 | No suggestion with that id. |

## POST /v1/suggestions/{suggestion_id}/dismiss

**Purpose:** marks a `new` suggestion `dismissed`.
**Auth:** admin session. **Side effects:** writes an audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | suggestion_id | string | yes | — | — |

### Response 200 (`SuggestionOut`)
Same shape as `GET /v1/suggestions`'s entries: `id`, `connection_id`, `kind`, `title`,
`description`, `rationale`, `status` (now `dismissed`), `template_id`, `score`, `evidence`, `spec`,
`generated_by`, `built_agent_id`, `knowledge_item_ids`.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| Code | Status | When |
| --- | --- | --- |
| not_found | 404 | No suggestion with that id. |
| conflict | 409 | The suggestion is not `new` (already `built` or `dismissed`). |

## POST /v1/suggestions/{suggestion_id}/build

**Purpose:** builds a suggestion (R6). For `agent`/`workflow` kinds, re-validates the stored `spec`
against the connection's current schema (the real, table-scoped SQL checker) and creates a draft
agent with workflow version 1 from it — deterministic, no model call. For `mcp_tool` kinds, marks
the suggestion `built`; the stored `spec` is the tool definition itself (consumed by SPEC-013).
**Auth:** admin session. **Side effects:** for `agent`/`workflow` kinds, creates an `agents` row and
a `workflows` row; writes an audit row either way.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | suggestion_id | string | yes | — | — |
| body | name | string | no | — | Overrides the agent's name (defaults to the suggestion's title). |

### Response 200 (`BuildOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| suggestion | `SuggestionOut` | yes | The suggestion, now `built`. |
| agent_id | string (nullable) | yes | The created agent's id; `null` for an `mcp_tool` suggestion. |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| Code | Status | When |
| --- | --- | --- |
| not_found | 404 | No suggestion with that id. |
| conflict | 409 | The suggestion is not `new`, or has no `spec` to build from. |
| validation_failed | 422 | The stored spec no longer validates against the connection's current schema. |

### Notes
`GET /v1/suggestions` with `connection_id`/`kind`/`status` covers the Suggestions page's filters;
see `docs/knowledge-map/suggestions.md` for the templates, evidence and scoring behind each
suggestion, and `docs/api/endpoints/builder.md` for the plain-English builder
(`POST /v1/agents/generate`). Build/test links: `core/builder/nodes.py` (`suggest_generate`,
`suggest_persist`), `apps/api/routes/suggestions.py`, `tests/unit/builder/`.
