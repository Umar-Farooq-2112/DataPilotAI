---
status: approved
owner: core/workflows
last_reviewed: 2026-11-29
purpose: The node catalog and workflow-validation routes (R10), documented before being coded per docs/api/README.md.
---
# Workflows API

## GET /v1/nodes

**Purpose:** return the node catalog (2 triggers, 9 blocks) with each node's config and output JSON
Schema and an example, for the visual editor and the builder (SPEC-011).
**Auth:** admin session (`require_admin`; not yet wired — see Notes).
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| type | string | yes | The node's `type`, e.g. `"db_read"`. |
| kind | string (`"block"` \| `"trigger"`) | yes | Whether it is a trigger or a block. |
| version | integer | yes | The node's version (always `1` in v1). |
| category | string (`"trigger"` \| `"data"` \| `"ai"` \| `"flow"` \| `"human"` \| `"output"`) | yes | The palette group. |
| display_name | string | yes | A short human name for the palette. |
| description | string | yes | One sentence describing what it does. |
| side_effects | string (`"none"` \| `"reads_database"` \| `"writes_database"` \| `"calls_model"` \| `"sends_notification"` \| `"waits_for_human"`) | yes | What kind of external effect it has, if any. |
| config_schema | object | yes | A JSON Schema the node's `config` must validate against. |
| output_schema | object | yes | A JSON Schema describing the node's output fields. |
| example | object | yes | An example `config` that validates against `config_schema`. |

Example response (one entry):
```json
[
  {
    "type": "db_read",
    "kind": "block",
    "version": 1,
    "category": "data",
    "display_name": "Read from database",
    "description": "Runs a single SELECT against the connected database.",
    "side_effects": "reads_database",
    "config_schema": { "type": "object", "properties": { "sql": { "type": "string" } }, "required": ["sql"] },
    "output_schema": { "type": "object", "properties": { "rows": { "type": "array" } } },
    "example": { "sql": "SELECT order_id, customer_id FROM orders WHERE status = 'pending'", "max_rows": 500 }
  }
]
```

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

None; this route cannot fail while the process is running.

### Notes
`core/workflows/schema.md` documents the 11 nodes and the final workflow JSON format. Code:
[apps/api/routes/workflows.py](../../../apps/api/routes/workflows.py). Tests:
[tests/unit/api/test_workflows_routes.py](../../../tests/unit/api/test_workflows_routes.py).

## POST /v1/workflows/validate

**Purpose:** validate a workflow definition (structure, node configs, expressions, paths, SQL) and
return every issue found, without executing anything.
**Auth:** admin session (`require_admin`; not yet wired — see Notes).
**Idempotency:** not applicable (safe, read-only; the same body always returns the same result).
**Side effects:** none. SQL in `db_read`/`db_write` nodes is parsed only, never executed.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | definition | object | yes | matches `docs/workflow/workflow.schema.json` | The workflow JSON to validate. |

Example request:
```json
{
  "definition": {
    "schema_version": 1,
    "name": "Minimal",
    "trigger": { "type": "schedule", "config": { "cron": "*/5 * * * *" } },
    "nodes": [{ "id": "find", "type": "db_read", "version": 1, "config": { "sql": "SELECT 1 AS one" } }],
    "edges": []
  }
}
```

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| valid | boolean | yes | `true` only when `errors` is empty. |
| errors | array of objects | yes | Every validation error: `path` (JSON pointer), `code`, `message`. |
| warnings | array of objects | yes | Non-blocking issues, same shape as `errors` (`db_write_without_approval`, `for_each_max_items_high`, `no_notify`). |

Example response (invalid):
```json
{
  "valid": false,
  "errors": [{ "path": "/nodes/0/type", "code": "unknown_node_type", "message": "unknown node type 'frobnicate'" }],
  "warnings": []
}
```

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 400 | validation_failed | the request body itself is malformed (missing `definition`, wrong JSON shape) | fix the request body |

A workflow that fails validation is still a `200` response with `valid: false`; the error codes are
the closed set in `docs/specs/SPEC-006-workflow-schema-and-nodes.md` R7.

### Notes
Validation is deterministic and collects every issue, not just the first. Code:
[apps/api/routes/workflows.py](../../../apps/api/routes/workflows.py),
[core/workflows/validate.py](../../../core/workflows/validate.py). Tests:
[tests/unit/api/test_workflows_routes.py](../../../tests/unit/api/test_workflows_routes.py),
[tests/unit/workflows/test_validate_fixtures.py](../../../tests/unit/workflows/test_validate_fixtures.py).

`require_admin` is SPEC-003's auth dependency; SPEC-003 was being built in parallel and had not
merged when these routes were written, so they are open for now. Wiring `require_admin` in is a
one-line addition once SPEC-003 lands.
