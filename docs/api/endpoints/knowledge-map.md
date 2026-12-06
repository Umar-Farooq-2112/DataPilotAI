---
status: implemented
owner: core/analyzer
last_reviewed: 2026-11-30
purpose: Analyze a connection, read the knowledge map summary, list and edit knowledge items (SPEC-008 R10).
---
# Knowledge map API

All routes require an admin session (`require_admin`). Every route also carries FastAPI's own
request-validation `422`, whose envelope's `detail`/`details` fields are the same shape as every
other endpoint's; it is not repeated per route below.

## POST /v1/connections/{connection_id}/analyze

**Purpose:** starts a durable analysis run (`kind=analysis`) for the connection.
**Auth:** admin session. **Idempotency:** one analysis per connection at a time; a second call
while one is queued/running/waiting on approval returns `409`. **Side effects:** starts an engine
run.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | connection_id | string | yes | — | The connection to analyze. |
| body | sample_policy | string | no | `stats_only` \| `masked_pii` \| `raw` | Overrides `ANALYZER_SAMPLE_POLICY` for this run. |
| body | include_tables | string[] | no | — | Restrict analysis to these tables. |
| body | exclude_tables | string[] | no | — | Skip these tables. |

### Response 202 (`RunStartedOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| run_id | string | yes | The started run's id (`run_...`). |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| Code | Status | When |
| --- | --- | --- |
| not_found | 404 | No connection with that id. |
| conflict | 409 | An analysis is already queued, running or waiting on approval for this connection. |

## GET /v1/connections/{connection_id}/knowledge-map

**Purpose:** summary of the connection's current knowledge map: latest snapshot, last analysis
run, and item counts by kind and status.
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | connection_id | string | yes | — | — |

### Response 200 (`KnowledgeMapSummaryOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| snapshot_id | string (nullable) | yes | The latest schema snapshot's id, or `null` if never analyzed. |
| snapshot_taken_at | string (date-time, nullable) | yes | — |
| last_run_id | string (nullable) | yes | — |
| last_run_status | string (nullable) | yes | — |
| last_run_cost_usd | number (nullable) | yes | — |
| counts_by_kind_status | object | yes | `{kind: {status: count}}` for the latest snapshot's items. |
| summary_markdown | string (nullable) | yes | SPEC-018 R4: the latest snapshot's human-readable analysis summary (markdown), rendered by `kb_persist` from that run's already-computed items; `null` before an analysis completes. |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| Code | Status | When |
| --- | --- | --- |
| not_found | 404 | No connection with that id. |

## GET /v1/knowledge-items

**Purpose:** filterable, cursor-paginated list of knowledge items.
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| query | connection_id | string | no | — | — |
| query | kind | string | no | `table_meaning` \| `column_meaning` \| `relationship` \| `rule` \| `trend` | — |
| query | status | string | no | `suggested` \| `confirmed` \| `rejected` | — |
| query | subject | string | no | — | Exact match. |
| query | search | string | no | — | Case-insensitive substring match on `title`. |
| query | cursor | string | no | — | The previous page's `next_cursor`. |
| query | limit | integer | no | 1-200, default 50 | — |

### Response 200 (`KnowledgeItemListOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| items | `KnowledgeItemOut[]` | yes | See the item shape below. |
| next_cursor | string (nullable) | yes | Pass back as `cursor` for the next page; `null` on the last page. |

`KnowledgeItemOut`: `id`, `connection_id`, `snapshot_id`, `kind`, `subject`, `title`, `body`
(object), `evidence` (object), `confidence` (number), `status`, `edited_by_user` (boolean),
`decided_by` (nullable string), `decided_at` (nullable date-time).

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
None beyond the standard envelope for malformed requests.

## GET /v1/knowledge-items/{item_id}

**Purpose:** one item's detail.
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | item_id | string | yes | — | — |

### Response 200 (`KnowledgeItemOut`)
Same shape as the list route's `items[]` entries: `id`, `connection_id`, `snapshot_id`, `kind`,
`subject`, `title`, `body`, `evidence`, `confidence`, `status`, `edited_by_user`, `decided_by`,
`decided_at`.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| Code | Status | When |
| --- | --- | --- |
| not_found | 404 | No item with that id. |

## PATCH /v1/knowledge-items/{item_id}

**Purpose:** confirm, reject or edit one item. Editing a rule's `params` re-validates them against
that rule type's model and recomputes `evidence` with a fresh bounded check query.
**Auth:** admin session. **Idempotency:** n/a (each call is its own edit). **Side effects:** writes
an audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | item_id | string | yes | — | — |
| body | status | string | no | `confirmed` \| `rejected` | Sets `decided_by`/`decided_at`. |
| body | edits | object | no | — | `description`/`semantic_type`/`pii` for any kind; `params`/`soft` for a `rule` item. |

### Response 200 (`KnowledgeItemOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | — |
| connection_id | string | yes | — |
| snapshot_id | string (nullable) | yes | — |
| kind | string | yes | — |
| subject | string | yes | — |
| title | string | yes | — |
| body | object | yes | — |
| evidence | object | yes | — |
| confidence | number | yes | — |
| status | string | yes | — |
| edited_by_user | boolean | yes | — |
| decided_by | string (nullable) | yes | — |
| decided_at | string (date-time, nullable) | yes | — |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| Code | Status | When |
| --- | --- | --- |
| not_found | 404 | No item with that id. |
| validation_failed | 422 | `edits.params` does not validate against the rule type's Pydantic model. |

## POST /v1/knowledge-items/bulk

**Purpose:** confirm or reject many items at once (the UI's bulk-confirm-high-confidence action
computes the qualifying `ids` client-side and passes them here).
**Auth:** admin session. **Side effects:** writes an audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | ids | string[] | yes | 1-500 items | — |
| body | status | string | yes | `confirmed` \| `rejected` | — |

### Response 200 (`BulkConfirmOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| updated | integer | yes | How many of `ids` were found and updated (unknown ids are silently skipped). |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
None beyond the standard envelope for malformed requests.
