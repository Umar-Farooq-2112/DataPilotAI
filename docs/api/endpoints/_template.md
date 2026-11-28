---
status: draft
owner: apps/api
last_reviewed: 2026-11-28
purpose: Template for an endpoint doc file; copy to <resource>.md.
---
# <Resource> API

One section per endpoint, written before the code.

## <METHOD> <path>

**Purpose:** one sentence
**Auth:** who may call it (v1: admin session)
**Idempotency:** is `Idempotency-Key` supported, and what it guarantees
**Side effects:** rows written, runs started, external calls made

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

Example request (JSON).

### Response `<status>`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |

Example response (JSON).

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

### Notes
Pagination, ordering, rate limits, related endpoints, links to code and tests.
