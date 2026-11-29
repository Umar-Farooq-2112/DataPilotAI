---
status: approved
owner: apps/api
last_reviewed: 2026-11-28
purpose: API conventions and the planned v1 endpoint index; each spec writes the per-endpoint docs.
---
# API conventions

- All product routes start with `/v1`. Health routes (`/healthz`, `/readyz`) are unversioned.
- JSON only. `Content-Type: application/json`.
- IDs are prefixed ULIDs: `conn_`, `ki_` (knowledge item), `sug_`, `agt_`, `wf_`, `run_`, `stp_`,
  `apr_`, `ntf_`, `req_`. Timestamps are ISO 8601 UTC.
- **Auth (v1):** one admin session cookie (`dp_session`, `HttpOnly`) from `POST /v1/auth/login`
  (SPEC-003); the FastAPI dependency `require_admin` guards every `/v1` route except that one and
  `GET /v1/system/info`, and also enforces the CSRF check below. The MCP server uses separate scoped
  access tokens.
- **CSRF (v1):** every `POST`, `PUT`, `PATCH` and `DELETE` except login must send `X-CSRF-Token`
  equal to the session's token (returned by `/v1/auth/login` and `/v1/auth/me`); `GET` is exempt.
  See [auth.md](endpoints/auth.md).
- **Pagination:** cursor based. `GET /v1/runs?limit=50&cursor=...` returns
  `{"items": [...], "next_cursor": "..." | null}`. Default limit 50, max 200.
- **Idempotency:** every `POST` accepts an `Idempotency-Key` header; the same key with the same
  body returns the original response; with a different body returns `409 idempotency_conflict`.
- **Long operations** (analyze, build, practice, run) return `202 Accepted` with a `run_id`;
  follow progress with `GET /v1/runs/{id}`.
- **Write-only fields:** passwords and API keys are accepted but never returned.
- Every response carries an `X-Request-Id` header, also present in errors.

## Error envelope
```json
{
  "error": {
    "code": "validation_failed",
    "message": "Human-readable summary",
    "details": [{"field": "port", "issue": "must be between 1 and 65535"}],
    "request_id": "req_01J..."
  }
}
```
Common codes: `validation_failed` (400), `unauthenticated` (401), `invalid_credentials` (401,
SPEC-003: wrong password or unknown email at login — the two are never distinguishable), `forbidden`
(403), `csrf_failed` (403, SPEC-003: missing or wrong `X-CSRF-Token`), `not_found` (404), `conflict` /
`idempotency_conflict` (409), `policy_blocked` (422), `rate_limited` (429, may carry `Retry-After`),
`upstream_unavailable` (502), `internal_error` (500).

## Endpoint doc format
Every endpoint gets a section in `docs/api/endpoints/<resource>.md` **before** it is coded:
Purpose · Auth · Idempotency · Side effects · Request (table of every field with type, required,
constraints, description, plus an example) · Response (every field plus an example) · Errors
(HTTP status, code, when, what the client should do) · Notes. The CI check (see
`docs/specs/SPEC-001-foundation.md`) verifies each OpenAPI operation has such a section with the
required headings and that field tables match the schema.

## Planned v1 endpoint index
Owner specs write the full docs. Paths are the contract to start from; a spec may refine them
but must update this index.

| Area | Method and path | Spec |
| --- | --- | --- |
| Health | `GET /healthz`, `GET /readyz`, `GET /v1/system/info` | 001 |
| Auth | `POST /v1/auth/login`, `POST /v1/auth/logout`, `GET /v1/auth/me` | 003 |
| LLM settings | `GET /v1/llm/providers`, `PUT /v1/llm/providers/{name}`, `POST /v1/llm/providers/{name}/health`, `GET /v1/llm/routes`, `PUT /v1/llm/routes` | 004 |
| Connections | `POST /v1/connections`, `GET /v1/connections`, `GET /v1/connections/{id}`, `DELETE /v1/connections/{id}`, `POST /v1/connections/{id}/test` | 005 |
| Workflows | `GET /v1/nodes` (node catalog), `POST /v1/workflows/validate` | 006 |
| Runs | `GET /v1/runs`, `GET /v1/runs/{id}`, `GET /v1/steps/{id}/payload/{kind}`, `POST /v1/runs/{id}/cancel` | 007 |
| Agents | `POST /v1/agents`, `GET /v1/agents`, `GET /v1/agents/{id}`, `PUT /v1/agents/{id}/workflow`, `POST /v1/agents/{id}/run`, `POST /v1/agents/{id}/publish`, `POST /v1/agents/{id}/pause`, `POST /v1/agents/{id}/resume`, `GET /v1/agents/{id}/versions` | 007, 011 |
| Knowledge map | `POST /v1/connections/{id}/analyze`, `GET /v1/connections/{id}/knowledge-map`, `GET /v1/knowledge-items`, `PATCH /v1/knowledge-items/{id}` | 008 |
| Approvals and undo | `GET /v1/approvals`, `POST /v1/approvals/{id}/decide`, `POST /v1/steps/{id}/undo` | 009 |
| Notifications | `GET /v1/notification-channels`, `POST /v1/notification-channels`, `GET /v1/notifications`, `POST /v1/notifications/{id}/read` | 010 |
| Suggestions and build | `GET /v1/suggestions`, `POST /v1/suggestions/{id}/build`, `POST /v1/agents/generate` | 011 |
| Practice | `POST /v1/agents/{id}/practice`, `GET /v1/runs/{id}/practice-report` | 012 |
| MCP | `POST /v1/mcp-endpoints`, `GET /v1/mcp-endpoints`, `DELETE /v1/mcp-endpoints/{id}` | 013 |
| Costs | `GET /v1/costs?group_by=agent\|run\|model\|day` | 014 |
