---
status: implemented
owner: apps/api
last_reviewed: 2026-11-28
purpose: The three health and system-info routes (R6), documented before being coded per docs/api/README.md.
---
# System API

## GET /healthz

**Purpose:** report that the api process is alive (no dependency checks).
**Auth:** none.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| status | string (`"ok"`) | yes | Always `"ok"` when the process can respond at all. |

Example response:
```json
{"status": "ok"}
```

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

None; this route cannot fail while the process is running.

### Notes
Used by the Docker healthcheck for the `api` service. See [execution](../../engine/execution.md) for how readiness differs from liveness.

## GET /readyz

**Purpose:** report whether the api process and its dependencies (Postgres, Redis) are ready to serve traffic.
**Auth:** none.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none (opens a short-lived connection to Postgres and Redis to check them).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| status | string (`"ready"` \| `"degraded"`) | yes | `"ready"` when every check is `"ok"`. |
| checks | object (string -> string) | yes | One entry per dependency, e.g. `{"postgres": "ok", "redis": "ok"}`. |

Example response (all dependencies up):
```json
{"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}
```

Example response (a dependency down, returned with HTTP 503):
```json
{"status": "degraded", "checks": {"postgres": "ok", "redis": "unreachable"}}
```

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 503 | — (body still carries `status`/`checks`, no error envelope) | one or more dependencies are unreachable | retry with backoff; do not route traffic here |

### Notes
Used by the Docker healthcheck for the `api` service and by `apps/web`'s one page (R10).

## GET /v1/system/info

**Purpose:** report the running build (name, version, git SHA, environment).
**Auth:** none.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| name | string | yes | Always `"datapilot"`. |
| version | string | yes | The application version (`pyproject.toml`). |
| git_sha | string | yes | The `GIT_SHA` environment variable, or `"unknown"` if unset. |
| env | string (`"local"` \| `"test"` \| `"prod"`) | yes | `APP_ENV` from settings. |

Example response:
```json
{"name": "datapilot", "version": "0.1.0", "git_sha": "abc1234", "env": "local"}
```

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

None; this route cannot fail while the process is running.

### Notes
Code: [apps/api/routes/system.py](../../../apps/api/routes/system.py). Tests:
[tests/unit/api/test_system_routes.py](../../../tests/unit/api/test_system_routes.py),
[tests/integration/test_readyz.py](../../../tests/integration/test_readyz.py).
