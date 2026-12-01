---
status: implemented
owner: apps/api
last_reviewed: 2026-12-01
purpose: The health, system-info and system-status routes (R6; SPEC-014 R7), documented before being coded per docs/api/README.md.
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

## GET /v1/system/status

**Purpose:** operator view (SPEC-014 R7): active workers, queue depth, scheduler leader, practice
copies and pending approvals, with a link to Grafana if configured.
**Auth:** admin session (`require_admin`).
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none (reads short-TTL Redis keys and a few cheap Postgres counts).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| workers | array of object | yes | One entry per worker with a live Redis heartbeat key (TTL 30s): `worker_id`, `started_at`, `concurrency`, `current_steps`. |
| queue_depth | integer | yes | Unleased `step_queue` rows. |
| oldest_ready_age_seconds | number | no (null if the queue is empty) | Age of the oldest unleased, ready step. |
| scheduler | object | no (null if no worker currently holds the leader lock) | `{worker_id, last_tick}`. |
| practice_copies | integer | yes | Scratch practice databases currently alive. |
| pending_approvals | integer | yes | Approvals with `status = 'pending'`. |
| grafana_url | string | no | `GRAFANA_URL` from settings, or null if not configured. |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | unauthenticated | no session | sign in |

### Notes
Code: [apps/api/routes/system.py](../../../apps/api/routes/system.py),
[core/observability/system_status.py](../../../core/observability/system_status.py). Workers write
`worker:<id>` (TTL 30s) in `apps/worker/main.py`'s heartbeat loop; the scheduler leader writes
`scheduler:leader` once per tick. See
[docs/architecture/observability.md](../../architecture/observability.md).
