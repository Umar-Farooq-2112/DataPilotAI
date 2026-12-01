---
status: implemented
owner: core/notifications
last_reviewed: 2026-11-30
purpose: Notification channels and the notifications inbox (SPEC-010 R6/R7).
---
# Notifications API

All routes require an admin session (`require_admin`). Every route also carries FastAPI's own
request-validation `422`, whose envelope's `detail`/`details` fields are the same shape as every
other endpoint's; it is not repeated per route below.

## POST /v1/notification-channels

**Purpose:** create an email or webhook channel.
**Auth:** admin session. **Idempotency:** none (each call creates a new channel). **Side
effects:** writes a `notification_channels` row, stores the secret (`password`/`secret`) in the
secrets store under a `secret://notification_channels/{id}/...` reference, audits the change.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | type | string | yes | `email` \| `webhook` | Channel type. |
| body | name | string | yes | — | Unique within the project. |
| body | config | object | yes | See below | `email`: `{host, port, username?, password?, from_address, security, timeout_s?}`. `webhook`: `{url, secret, headers?, timeout_s?}`. `security` is `none` \| `starttls` \| `tls`. |

Example request (JSON):
```json
{
  "type": "webhook",
  "name": "ops-channel",
  "config": {"url": "https://ops.example.com/hooks/datapilot", "secret": "whsec_..."}
}
```

### Response 201 (`ChannelOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `nch_...`. |
| type | string | yes | `email` \| `webhook`. |
| name | string | yes | — |
| created_at | string (date-time) | yes | — |
| updated_at | string (date-time) | yes | — |

`config` is never returned (write-only secrets, AC7): `password`/`secret` never appear in any
response, log or audit row.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 400 | validation_failed | Unknown `type`, or `config` doesn't match its schema. | Fix the request. |

## GET /v1/notification-channels

**Purpose:** list every channel for the tenant.
**Auth:** admin session. **Side effects:** none.

### Request
None beyond the admin session.

### Response 200 (`ChannelOut[]`)
Same shape as the create response (`id`, `type`, `name`, `created_at`, `updated_at`), ordered by
name.

### Errors
None beyond the standard `detail` envelope for malformed requests.

## GET /v1/notification-channels/{channel_id}

**Purpose:** one channel's detail (no secrets).
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | channel_id | string | yes | — | The channel to fetch. |

### Response 200 (`ChannelOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `nch_...`. |
| type | string | yes | `email` \| `webhook`. |
| name | string | yes | — |
| created_at | string (date-time) | yes | — |
| updated_at | string (date-time) | yes | — |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | No channel with that id. | Stop. |

## PUT /v1/notification-channels/{channel_id}

**Purpose:** rename a channel and/or replace its config (the whole `config`, including the
secret, is replaced — there is no partial secret update).
**Auth:** admin session. **Side effects:** same as create, plus an audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | channel_id | string | yes | — | The channel to update. |
| body | name | string | no | — | — |
| body | config | object | no | Same shape as create | — |

### Response 200 (`ChannelOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `nch_...`. |
| type | string | yes | `email` \| `webhook`. |
| name | string | yes | — |
| created_at | string (date-time) | yes | — |
| updated_at | string (date-time) | yes | — |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | No channel with that id. | Stop. |
| 400 | validation_failed | `config` doesn't match the channel's type. | Fix the request. |

## DELETE /v1/notification-channels/{channel_id}

**Purpose:** delete a channel and its stored secret.
**Auth:** admin session. **Side effects:** deletes the row and the secret; audits the change.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | channel_id | string | yes | — | The channel to delete. |

### Response 204
No body.

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | No channel with that id. | Stop. |
| 409 | conflict | A **published** workflow's `notify` node still references this channel (`channel_id`). | Remove the reference first (publish a new workflow version without it). |

## POST /v1/notification-channels/{channel_id}/test

**Purpose:** send a test message over the channel and report the result.
**Auth:** admin session. **Idempotency:** each call is a distinct test send. **Side effects:**
sends a real message (email/webhook) and writes a `notifications` history row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | channel_id | string | yes | — | The channel to test. |

### Response 200 (`TestChannelResponse`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| ok | boolean | yes | Whether delivery succeeded. |
| detail | string (nullable) | yes | The provider's error, when `ok` is `false`. |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | No channel with that id. | Stop. |

## GET /v1/notifications

**Purpose:** list notifications (the inbox), filterable, newest first.
**Auth:** admin session. **Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| query | status | string | no | `unread` \| `read` \| `sent` \| `failed` | — |
| query | run_id | string | no | — | — |
| query | channel_type | string | no | `email` \| `webhook` \| `in_app` | — |
| query | before_id | string | no | — | Cursor. |
| query | limit | integer | no | 1-200, default 50 | — |

### Response 200 (`NotificationOut[]`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `ntf_...`. |
| run_id | string (nullable) | yes | — |
| channel_type | string | yes | `email` \| `webhook` \| `in_app`. |
| kind | string | yes | `workflow_notify` (a `notify` step) \| `approval_created` \| `run_failed` (platform events, R8). |
| title | string | yes | — |
| body | string (nullable) | yes | — |
| payload | object | yes | Delivery metadata (recipients without secrets) and/or `{link}`. |
| status | string | yes | `unread` \| `read` \| `sent` \| `failed`. |
| created_at | string (date-time) | yes | — |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
None beyond the standard `detail` envelope for malformed requests.

## GET /v1/notifications/unread-count

**Purpose:** the bell badge's count.
**Auth:** admin session. **Side effects:** none.

### Request
None beyond the admin session.

### Response 200 (`UnreadCountOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| count | integer | yes | — |

### Errors
None beyond the standard `detail` envelope for malformed requests.

## POST /v1/notifications/{notification_id}/read

**Purpose:** mark one notification read.
**Auth:** admin session. **Idempotency:** marking an already-read notification read again is a
no-op. **Side effects:** sets `status='read'`.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | notification_id | string | yes | — | The notification to mark read. |

### Response 200 (`NotificationOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `ntf_...`. |
| run_id | string (nullable) | yes | — |
| channel_type | string | yes | `email` \| `webhook` \| `in_app`. |
| kind | string | yes | `workflow_notify` \| `approval_created` \| `run_failed`. |
| title | string | yes | — |
| body | string (nullable) | yes | — |
| payload | object | yes | See `GET /v1/notifications`. |
| status | string | yes | `read`. |
| created_at | string (date-time) | yes | — |

(A `422` from request validation, not shown here, uses the standard `detail` field.)

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | No notification with that id. | Stop. |

## POST /v1/notifications/read-all

**Purpose:** mark every unread notification read.
**Auth:** admin session. **Side effects:** sets `status='read'` on every unread row.

### Request
None beyond the admin session.

### Response 200 (`MarkAllReadOut`)
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| marked | integer | yes | How many rows changed. |

### Errors
None beyond the standard `detail` envelope for malformed requests.

### Notes
- The `notify` node's exactly-once delivery guarantees (R5) are documented in
  `docs/engine/execution.md`; the SSRF protection the `webhook` channel reuses is documented in
  `docs/architecture/security.md`.
- See `docs/workflow/nodes/notify.md` for the node's config/output shape.
