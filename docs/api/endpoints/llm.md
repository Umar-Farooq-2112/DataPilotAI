---
status: implemented
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: Provider, route and price settings for the LLM gateway, plus a one-click test call (SPEC-004 R7).
---
# LLM settings API

All routes require `require_admin` (a placeholder until SPEC-003's real single-admin auth lands;
see `apps/api/deps.py`). v1 is single-tenant: every route operates on the one bootstrapped tenant.

## GET /v1/llm/providers

**Purpose:** list every configured provider for the tenant.
**Auth:** admin.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| name | string | yes | The provider's configured name (e.g. `"openai"`). |
| kind | string | yes | One of the 7 registered kinds. |
| config | object | yes | Non-secret config for this kind (never includes the key). |
| has_key | boolean | yes | Whether an `api_key_ref` is set. |
| enabled | boolean | yes | Whether routes may use this provider. |
| last_health | object or null | yes | `{ok, checked_at, detail}`, or `null` if never checked. |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

None beyond the standard envelope (`401 unauthenticated` if the admin dependency is enforced).

### Notes
Keys are write-only: `config` never contains `api_key` or `api_key_ref`.

## DELETE /v1/llm/providers/{name}

**Purpose:** remove one configured provider by name.
**Auth:** admin.
**Idempotency:** not naturally idempotent (a second call 404s); no `Idempotency-Key` needed for a
delete-by-name.
**Side effects:** deletes the `llm_providers` row; deletes its secret (`secret://llm/<name>`) from
the secrets store if `api_key_ref` was set; writes an audit row; invalidates the gateway's cached
routes for the tenant (R2). `model_routes` rows naming this provider are left as-is (`provider_name`
is a plain string, not a foreign key - SPEC-004 R4) and will simply fail to resolve at call time.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | name | string | yes | | The provider's name. |

### Response 204
No body.

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no provider with that name | check the name |

## PUT /v1/llm/providers/{name}

**Purpose:** create or update one provider by name.
**Auth:** admin.
**Idempotency:** naturally idempotent (an upsert by `name`); the generic `Idempotency-Key` header
is not required.
**Side effects:** writes `llm_providers`; if `api_key` is given, writes the secrets store under
`secret://llm/<name>`, never the database; writes an audit row; invalidates the gateway's cached
routes for the tenant (R2).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | name | string | yes | `^[a-z0-9_-]+$` (it becomes `secret://llm/<name>`) | The provider's name. |
| body | kind | string | yes | one of the 7 registered kinds | |
| body | config | object | no | validated against the kind's config model | Non-secret config. Every kind accepts an optional `model` (for `azure_openai`, the deployment name) used only by the health check below; a route's own `model` is unaffected. |
| body | api_key | string | no | | Write-only; stored via the secrets store, never echoed back. |
| body | enabled | boolean | no | default `true` | |

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| name | string | yes | |
| kind | string | yes | |
| config | object | yes | |
| has_key | boolean | yes | |
| enabled | boolean | yes | |
| last_health | object or null | yes | |

### Response 422
FastAPI's own request-validation error for malformed input (not this route's `validation_failed`
logic, which returns `400`): `{"detail": [...]}` (Pydantic's per-field error list).

| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| detail | array of objects | yes | |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 400 | validation_failed | `name` isn't `^[a-z0-9_-]+$`, `kind` is unknown, or `config` fails that kind's schema | fix the request |

### Notes
`has_key` is `true` immediately after a successful call with `api_key` set; the key itself is
never in the database, logs or any API response (acceptance criterion 11).

## POST /v1/llm/providers/{name}/health

**Purpose:** run the provider's `health()` and store the result.
**Auth:** admin.
**Idempotency:** safe to repeat; each call re-runs the check and overwrites the stored result.
**Side effects:** one live call to the provider (or none, for `fake`); writes
`llm_providers.last_health_*`; writes an audit row.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| path | name | string | yes | | The provider's name. |

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| ok | boolean | yes | |
| checked_at | string (date-time) | yes | |
| detail | string or null | yes | A short, key-free diagnostic on failure. |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 404 | not_found | no provider with that name | check the name |

### Notes
`detail` is sanitized the same way a mapped `LLMError` is (R10): never a key, never prompt text.

## GET /v1/llm/routes

**Purpose:** list the ordered provider+model candidates for every tier.
**Auth:** admin.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
A JSON object keyed by tier (`small`, `mid`, `top`, `decide`); each value is an ordered array of:

| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| provider | string | yes | A configured provider's `name`. |
| model | string | yes | The provider-specific model id (or Azure deployment name). |
| mode | string (`"generate"` \| `"structured_generate"` \| `"decide"`) | yes | |
| capabilities_override | object or null | yes | Overrides the provider's default `ModelCapabilities`. |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

None beyond the standard envelope.

## PUT /v1/llm/routes

**Purpose:** replace every tier's routes atomically.
**Auth:** admin.
**Idempotency:** naturally idempotent (a full replace); the generic `Idempotency-Key` header is
not required.
**Side effects:** deletes and re-inserts every `model_routes` row for the tenant in one
transaction; writes an audit row; invalidates the gateway's cached routes for the tenant (R2).

### Request
Body: a JSON object keyed by tier, same shape as the response above (`provider`, `model`, `mode`,
`capabilities_override`).

| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | provider | string | yes | must name an existing provider | |
| body | model | string | yes | | |
| body | mode | string | no | default `"generate"` | |
| body | capabilities_override | object | no | | |

### Response 200
Same shape as `GET /v1/llm/routes`.

### Response 422
Two different shapes share this status: FastAPI's own request-validation error
(`{"detail": [...]}`, Pydantic's per-field error list) for malformed input, and this route's own
`policy_blocked` envelope (see the `422` row below) for a route that fails the decide-capability
check.

| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| detail | array of objects | yes | |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 400 | validation_failed | an unknown tier, or a route names a provider that doesn't exist | fix the request |
| 422 | policy_blocked | a `decide` tier route uses a provider with no native `decide` capability and `mode` isn't `structured_generate` | use a decide-capable provider or `mode: structured_generate` (acceptance criterion 10) |

## GET /v1/llm/prices

**Purpose:** list every `model_prices` row for the tenant.
**Auth:** admin.
**Idempotency:** not applicable (safe, read-only).
**Side effects:** none.

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

No parameters.

### Response 200
Array of:

| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| provider_kind | string | yes | |
| model | string | yes | |
| input_per_mtok | number | yes | USD per 1,000,000 input tokens. |
| output_per_mtok | number | yes | USD per 1,000,000 output tokens. |
| cached_input_per_mtok | number | yes | USD per 1,000,000 cached-input tokens. |
| effective_from | string (date-time) | yes | |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

None beyond the standard envelope.

## PUT /v1/llm/prices

**Purpose:** upsert one or more price rows.
**Auth:** admin.
**Idempotency:** naturally idempotent (an upsert by `(provider_kind, model, effective_from)`).
**Side effects:** writes `model_prices`; writes an audit row.

### Request
Body: an array of:

| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | provider_kind | string | yes | | |
| body | model | string | yes | | |
| body | input_per_mtok | number | yes | | |
| body | output_per_mtok | number | yes | | |
| body | cached_input_per_mtok | number | yes | | |
| body | effective_from | string (date-time) | yes | | |

### Response 200
Same shape as `GET /v1/llm/prices`.

### Response 422
FastAPI's own request-validation error: `{"detail": [...]}` (Pydantic's per-field error list).

| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| detail | array of objects | yes | |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |

None beyond the standard envelope.

## POST /v1/llm/test

**Purpose:** make one real call for a tier and show exactly what happened, including fallbacks.
**Auth:** admin.
**Idempotency:** not applicable (an intentional live call every time).
**Side effects:** one real call to a provider (billed); writes `cost_entries` rows, one per attempt
including any fallback (R5); no `Idempotency-Key` support (a deliberate test call is never
deduplicated).

### Request
| Where | Name | Type | Required | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| body | tier | string (`"small"` \| `"mid"` \| `"top"`) | yes | | |
| body | prompt | string | yes | | |

### Response 200
| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| text | string or null | yes | |
| usage_input_tokens | integer | yes | |
| usage_output_tokens | integer | yes | |
| usd | number | yes | Total across every attempt (fallbacks included). |
| provider | string | yes | The provider that actually answered. |
| model | string | yes | |
| latency_ms | integer | yes | |
| attempts | array | yes | One entry per attempt, in order, each `{provider, model, status, error_class, usd}`. |

### Response 422
FastAPI's own request-validation error: `{"detail": [...]}` (Pydantic's per-field error list) -
e.g. `tier` not one of `small`/`mid`/`top`.

| Field | Type | Always present | Description |
| --- | --- | --- | --- |
| detail | array of objects | yes | |

### Errors
| HTTP | code | When | Client should |
| --- | --- | --- | --- |
| 502 | upstream_unavailable | every route candidate failed | check `detail.attempts` in the error body for what was tried |

### Notes
`attempts` is reconstructed from the `cost_entries` rows this call wrote (every attempt is billed
and logged per R5/R10), not from a separate in-memory trace, so it is exactly what the cost ledger
and UI "Test" button agree on. Code:
[apps/api/routes/llm.py](../../../apps/api/routes/llm.py). Tests:
[tests/integration/llm_gateway/test_api_llm.py](../../../tests/integration/llm_gateway/test_api_llm.py).
