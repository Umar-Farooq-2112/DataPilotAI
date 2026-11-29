---
status: implemented
owner: apps/api
last_reviewed: 2026-11-28
purpose: The three auth endpoints (SPEC-003 R3): login, logout and the current session.
---
# Auth API

Single-admin session auth (SPEC-003). See [web-app.md](../../architecture/web-app.md) for the
cookie/CSRF flow from the browser's side.

## POST /v1/auth/login

**Purpose:** verify an email and password and start a server-side session.
**Auth:** none (this is the one `/v1` route that does not require a session).
**Idempotency:** not idempotency-key based; repeated calls each start a new session.
**Side effects:** on success, writes a Redis `session:<sha256(session_id)>` key and sets the
`dp_session` cookie; on failure, increments the Redis login-attempt counter for `email`+client IP.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | email | string | yes | — | The admin's email (matched case-insensitively). |
| body | password | string | yes | — | The plaintext password, verified against the stored argon2id hash. |

Example request:
```json
{"email": "admin@example.com", "password": "correct horse battery staple"}
```

### Response `200`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| user | object | yes | The signed-in user. |
| user.id | string | yes | Prefixed ULID (`usr_...`). |
| user.email | string | yes | The user's email, as stored. |
| user.role | string (`"admin"`) | yes | Always `"admin"` in v1. |
| user.tenant_id | string | yes | The user's tenant (`ten_...`). |
| csrf_token | string | yes | The session's CSRF token; keep it in memory only (R7). |

Example response:
```json
{
  "user": {"id": "usr_01J...", "email": "admin@example.com", "role": "admin", "tenant_id": "ten_01J..."},
  "csrf_token": "n9f1...redacted"
}
```
The response also sets `Set-Cookie: dp_session=...; HttpOnly; SameSite=Lax; Path=/` (plus `Secure`
when `APP_ENV=prod` or `COOKIE_SECURE=true`).

### Response `422`
FastAPI's standard request-validation error, returned when `email` or `password` is missing or not
a string (not the error envelope; this is the one route where that distinction matters, since login
itself is what the envelope's codes below apply to once the body shape is valid).

| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| detail | array of objects | yes | One entry per invalid field: `{loc, msg, type}`. |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | `invalid_credentials` | wrong password, or no user with that email | show a generic "incorrect email or password"; never say which one was wrong |
| 429 | `rate_limited` | 5 failed attempts for this email+IP within 15 minutes | wait until the `Retry-After` header's seconds have passed |

### Notes
Wrong password and unknown email return byte-for-byte identical bodies, and an unknown email still
pays the cost of one argon2 verification, so timing cannot be used to enumerate accounts. The rate
limit counter is per email+IP (SHA-256 hashed as the Redis key) and is cleared on a successful
login. Code: [apps/api/routes/auth.py](../../../apps/api/routes/auth.py),
[core/common/passwords.py](../../../core/common/passwords.py),
[core/common/rate_limit.py](../../../core/common/rate_limit.py). Tests:
[tests/integration/test_auth_flow.py](../../../tests/integration/test_auth_flow.py).

## POST /v1/auth/logout

**Purpose:** end the current session.
**Auth:** admin session (`require_admin`), including its CSRF check.
**Idempotency:** safe to call more than once; a second call with no session returns `401`.
**Side effects:** deletes the session's Redis key; clears the `dp_session` cookie.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No body. Header `X-CSRF-Token` is required (see Errors).

### Response `204`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |

No body.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | `unauthenticated` | no session, or the session has expired | redirect to `/login` |
| 403 | `csrf_failed` | `X-CSRF-Token` missing or does not match the session's token | retry once with the token from `/v1/auth/me`, then re-login |

### Notes
Code: [apps/api/routes/auth.py](../../../apps/api/routes/auth.py),
[apps/api/deps.py](../../../apps/api/deps.py). Tests:
[tests/integration/test_auth_flow.py](../../../tests/integration/test_auth_flow.py).

## GET /v1/auth/me

**Purpose:** return the signed-in user, and (R7) a fresh `csrf_token` for the current session, so
the browser can recover it after a page reload (the token is only otherwise returned at login).
**Auth:** admin session (`require_admin`).
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none (refreshes the session's sliding TTL, like any authenticated request).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters. `GET` needs no `X-CSRF-Token`.

### Response `200`
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| id | string | yes | Prefixed ULID (`usr_...`). |
| email | string | yes | The user's email. |
| role | string (`"admin"`) | yes | Always `"admin"` in v1. |
| tenant_id | string | yes | The user's tenant (`ten_...`). |
| csrf_token | string | yes | The session's current CSRF token. |

Example response:
```json
{"id": "usr_01J...", "email": "admin@example.com", "role": "admin", "tenant_id": "ten_01J...", "csrf_token": "n9f1...redacted"}
```

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 401 | `unauthenticated` | no `dp_session` cookie, or the session has expired | redirect to `/login?next=<path>` |

### Notes
Called once on app load (R7) so the client can hold the CSRF token in memory without ever reading
it from a cookie or `localStorage`. Code: [apps/api/routes/auth.py](../../../apps/api/routes/auth.py).
Tests: [tests/integration/test_auth_flow.py](../../../tests/integration/test_auth_flow.py).
