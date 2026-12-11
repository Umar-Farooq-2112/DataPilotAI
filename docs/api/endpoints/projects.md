---
status: implemented
owner: core/common
last_reviewed: 2026-12-11
purpose: Projects API -- lists the tenant's projects, so the connection-create form can offer a dropdown instead of an undiscoverable free-text project id.
---
# Projects API

Projects are still seeded, not self-service: there is no create/update/delete route yet. This
API exists only to read the projects that already exist, for the connection-create form's
dropdown.

## GET /v1/projects

**Purpose:** list the tenant's projects (id and name), ordered by name.
**Auth:** single admin session.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | `prj_...`. |
| name | string | yes | Display name. |

Example response:
```json
[{"id": "prj_01...", "name": "Default"}]
```

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

None beyond the standard envelope.

### Notes
Used by the connection-create form's "Project" dropdown (`apps/web/app/(app)/connections/
page.tsx`), which defaults to the first project returned if none is already selected.
