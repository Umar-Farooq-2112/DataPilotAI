---
status: implemented
owner: core/channels
last_reviewed: 2026-12-06
purpose: Let a user configure a webhook (per tool, or for an entire MCP endpoint) that fires whenever a tool is called, delivered durably through the worker queue with the same signed, SSRF-protected delivery SPEC-010's notification webhook already uses.
---
# SPEC-019: Tool-call webhooks

**Status:** implemented
**Depends on:** SPEC-010 (notifications, implemented - reuses its signed-webhook delivery and `netguard`), SPEC-013 (MCP channel, implemented)
**Modules touched:** `core/notifications` (extract a reusable delivery function), `core/channels/mcp` (new `webhooks.py`), `core/channels/models.py`, `apps/api/routes/mcp_endpoints.py`, `apps/mcp/dispatch.py`, `apps/worker`, `apps/web`, `migrations/`

## Goal

Today an MCP tool call is only visible inside Datapilot (the calls log, the test-call console). A user who wants their own system to react in real time to a tool being
called - e.g. post a Slack message when `cancel_order` runs, or sync a CRM when any tool on an endpoint is called - has no way to do that. This spec adds an optional
webhook, configurable per tool or for an entire endpoint, fired after every real call to that tool/endpoint, with a user-authored body so they can extract exactly the
fields they want (tool name, request, response, status, timing) using named keywords.

## Behavior

On an MCP endpoint's detail page, each tool card gets a "Webhook" action, and the endpoint header gets one too (fires for every tool on that endpoint, in addition to any
per-tool webhook). Each lets the user set a URL, an HMAC secret, and an optional body template using keywords like `{{tool_name}}`, `{{status}}`, `{{response}}`. When a
tool call finishes (from a real MCP client or the UI's "Try it" console), a delivery is queued - never sent inline, so a slow or dead webhook never adds latency to the
tool call itself - and the worker delivers it with retries and backoff, the same signed-POST, SSRF-protected mechanism SPEC-010's notification webhook channel already
uses.

## Requirements

**R1 Webhook config, per tool and per endpoint.** `channel_endpoints.scope` gains `"webhooks": {"endpoint": {...} | absent, "tools": {"<tool_name>": {...}, ...}}`. Each
stored entry: `{url, secret_ref, body_template: str | None, enabled: bool}` - `secret_ref` points at the secrets store (`secret://mcp-endpoints/<id>/webhook` or
`.../tools/<name>/webhook`), mirroring `core/notifications/channels.py`'s existing write-only-secret pattern exactly. A tool's webhook and the endpoint's webhook are
independent: a call with both configured and enabled fires both, each as its own delivery.

**R2 Config API.** `PUT /v1/mcp-endpoints/{id}/webhook` and `PUT /v1/mcp-endpoints/{id}/tools/{tool_name}/webhook` (body: `{url, secret, body_template?, enabled}`) create
or replace that config; `DELETE` on the same paths removes it (and its secret). Responses never include the secret (`has_secret: bool` only, same as every other
write-only-secret config in this codebase). `GET`/`PATCH /v1/mcp-endpoints/{id}` responses gain `webhook: WebhookOut | None` on the endpoint and on each tool.

**R3 Keyword body template.** `body_template` is free text (expected to be JSON) with `{{keyword}}` placeholders, substituted textually before the result is sent as the
request body. Keywords: `tool_name`, `endpoint_id`, `status`, `duration_ms`, `row_count`, `called_at` (ISO 8601) substitute as their JSON-encoded scalar value;
`request`/`response` substitute as raw JSON (so `"data": {{response}}` nests correctly; `response` is `{status, row_count, columns, rows, affected_rows, message}` -
already PII-scrubbed, since MCP tool output columns already exclude PII at tool-definition time (SPEC-013 R3) - never a second scrubbing pass here). No `body_template`
set -> the full default payload (every keyword's value, as one JSON object) is sent.

**R4 Durable, queued delivery - never inline.** A real tool call (not a `rate_limited`/`blocked` rejection before execution; those are about the call never actually
running) enqueues 0-2 `tool_webhook_deliveries` rows (endpoint-level and/or tool-level, whichever are configured and enabled) in the same transaction as its `mcp_calls`
row - one `INSERT`, no network call, so this never adds latency to the tool's response. A dedicated worker loop claims pending rows (`FOR UPDATE SKIP LOCKED`, leased,
mirroring `core/engine/runner.py`'s `claim_step`/`reap_expired_leases` pattern so a crashed worker's claim is reclaimed rather than stuck forever), renders the payload,
and delivers it through the signed-POST/SSRF-protected function extracted from `core/notifications/webhook.py` (R3 of SPEC-010) - the exact same delivery mechanics, not
a reimplementation. Idempotency key (this repo's hard rule, "every external effect has an idempotency key"): unique `(mcp_call_id, target_scope, tool_name)` per
delivery row, and the HTTP request itself carries `Idempotency-Key: <delivery_id>` the same way the notification webhook already does.

**R5 Retry and failure.** 3 attempts total per delivery (matching SPEC-010's webhook channel), backoff via `core/engine/runner.py`'s `backoff_seconds`, no retry on a 4xx
response. A delivery that exhausts its attempts is marked `failed` with the last error, not retried further and not silently dropped - visible in the endpoint's webhook
config UI as a small recent-deliveries list (reusing the calls-log UI pattern).

**R6 UI.** Endpoint header: a "Webhooks" button opens a small form (URL, secret, body template textarea with the keyword list shown, enable toggle, Save/Remove). Each
tool card: a "Webhook" button, same form, scoped to that tool. Both show whether a webhook is currently configured (without ever showing the secret) and the status of
its last few deliveries.

## Contracts

- **API:** `PUT/DELETE /v1/mcp-endpoints/{id}/webhook`, `PUT/DELETE /v1/mcp-endpoints/{id}/tools/{tool_name}/webhook`. `docs/api/endpoints/mcp.md` updated.
- **Data:** new table `tool_webhook_deliveries` (migration `0010`): `id` (prefix `whd`), `tenant_id`, `endpoint_id`, `mcp_call_id`, `target_scope` (`endpoint`|`tool`),
  `tool_name` (nullable), `url`, `secret_ref`, `payload` (jsonb, the rendered keyword values - not the rendered body text itself, so a worker restart re-renders against
  the current template if the config changed before the row was claimed... no - see Open questions), `body_template_snapshot` (text, nullable), `status`
  (`pending`|`delivering`|`delivered`|`failed`), `attempt`, `max_attempts` default 3, `lease_owner`, `lease_expires_at`, `response_status` (nullable),
  `last_error` (nullable), `created_at`, `updated_at`. Unique `(mcp_call_id, target_scope, tool_name)`.
- **Interfaces:** `core/notifications/webhook.py` gains `deliver_signed_webhook(url, secret, body: bytes, *, headers, timeout_s) -> SendResult`, extracted from
  `WebhookChannel.send` (no behavior change to SPEC-010's existing channel - its own tests must still pass unchanged).

## Acceptance criteria

1. Given a tool with a configured, enabled webhook, when that tool is called (MCP or UI test-call) and succeeds, then exactly one delivery row is created and the
   configured URL receives a signed POST within the worker's next poll.
2. Given both a tool-level and an endpoint-level webhook configured, when that tool is called, then both fire, as two independent deliveries.
3. Given a `body_template` using `{{tool_name}}`, `{{response}}` and `{{status}}`, then the delivered body is valid JSON with those fields correctly substituted
   (`response` as nested JSON, not an escaped string).
4. Given no `body_template`, then the default full payload is delivered.
5. Given a webhook URL pointing at a blocked address (link-local, cloud metadata, or private in prod), then no delivery is attempted and the row is marked `failed`
   with `host_not_allowed` on the first attempt (no retry wasted on a request that will never be allowed).
6. Given a receiver returning 500 three times, then 3 attempts are made (with backoff) and the row ends `failed`; given a receiver returning 400, then only 1 attempt is
   made.
7. Given a rate-limited or concurrency-blocked call (rejected before the tool ever ran), then no webhook delivery is enqueued.
8. Given the same tool call recorded twice (should never happen, but the unique constraint is the actual guard), then at most one delivery row per target exists.
9. Given the UI, then a webhook can be set, edited, removed and its secret is never returned by any API response; the endpoint's and a tool's current webhook status and
   recent delivery outcomes are visible.

## Out of scope

Per-event-type filtering (only "every call" exists in v1, not "only on error" or similar); webhook delivery for analysis/agent events (this spec is MCP tool calls only);
a generic workflow-level webhook trigger (that's the existing `notify` node, unrelated to this); signature verification tooling for the receiver (the HMAC scheme is
identical to SPEC-010's, already documented there); UI template editor validation beyond "is it valid JSON after substitution" (malformed JSON after substitution is
simply delivered as-is and will fail on the receiver's side - no magic repair).

## Test plan

Unit: `core/channels/mcp/webhooks.py` (template rendering incl. nested-JSON substitution, enqueue idempotency via the unique constraint, config storage/removal incl.
secret cleanup). `core/notifications/webhook.py`'s existing test suite must still pass unchanged after the extraction. Integration: a local HTTP receiver (`respx` or a
real bound socket) proving the full enqueue -> worker-claims -> delivers -> marks-delivered path, retry/backoff on 5xx, no-retry on 4xx, and the SSRF block.

## Docs to update

`docs/api/endpoints/mcp.md`, `docs/architecture/mcp.md` (note the new delivery path and that it reuses SPEC-010's signed-webhook mechanics).

## Open questions

None - `payload` stores the keyword *values* (tool_name/status/response/etc, already JSON-safe and already PII-scrubbed) at enqueue time, and `body_template_snapshot`
stores the template text as configured at enqueue time; the worker renders by substituting the stored values into the stored template snapshot, so a later edit to the
live webhook config never changes an already-queued delivery's content - matching "production, not POC" auditability (what was promised to be sent is exactly what gets
sent, even if the config changes a second later).

## Implemented

- **R1/R2 Config + API:** `core/channels/mcp/webhooks.py` (`ToolWebhookIn`/`ToolWebhookOut`, `set_webhook`/`remove_webhook`/`webhook_out`), stored in
  `channel_endpoints.scope.webhooks`. `apps/api/routes/mcp_endpoints.py`: `PUT/DELETE /v1/mcp-endpoints/{id}/webhook` and
  `.../tools/{tool_name}/webhook`. Deviation: `secret` is optional on `ToolWebhookIn` - omitting it on an update keeps the existing stored secret
  unchanged (raises `WebhookSecretRequired` → `422 secret_required` if there is no existing webhook yet); R2 as originally written implied `secret`
  was always required, which would have forced re-entering it on every URL/template edit.
- **R3 Keyword template:** `render_payload` in the same module; keywords kept in sync with `WebhookConfigDialog.tsx`'s displayed list.
- **R4/R5 Durable delivery:** migration `0010` (`tool_webhook_deliveries`, `ToolWebhookDelivery` in `core/channels/models.py`). `enqueue_deliveries`
  called from `apps/mcp/dispatch.py`'s `_handle_call` and `apps/api/routes/mcp_endpoints.py`'s `test_call_mcp_endpoint_route` (both right after their
  existing `record_call`, never from the two early-return rate-limited/concurrency-blocked branches). `claim_delivery`/`deliver_one`/
  `reap_expired_deliveries` run from new loops in `apps/worker/main.py` (`webhook_delivery_loop`, `webhook_reaper_loop`). `core/notifications/
  webhook.py`'s `WebhookChannel.send` was refactored to call a newly-extracted `deliver_signed_webhook`, reused unchanged by `deliver_one` - SPEC-010's
  own webhook test suite (`tests/unit/notifications/test_webhook.py`) passes unchanged, confirming no behavior change there.
- **R6 UI:** `apps/web/src/components/mcp/WebhookConfigDialog.tsx` (shared form), wired into `McpEndpointDetail.tsx` as a "Webhooks" header button
  and a per-tool "Webhook" button on each `ToolCard`.
- Tests: `tests/unit/channels/mcp/test_webhooks.py` (template rendering, config storage/removal, enqueue targeting, the real-ULID secret-ref
  regression below). `apps/web/src/components/mcp/McpEndpointDetail.test.tsx` (two new tests covering the endpoint-level and per-tool save paths).
- **Real bug found and fixed during manual live verification** (not caught by the unit tests above, which used a plain `conn_1`-style fixture id,
  not a real uppercase ULID): `_secret_ref` embedded the endpoint id verbatim, but `core/common/secrets.py`'s `validate_ref` only allows lowercase
  characters while real ids are uppercase Crockford-base32 ULIDs - the very first `set_webhook` call raised `InvalidSecretRef`. Fixed by lowercasing
  the id, matching `core/db_gateway/gateway.py`'s existing `_secret_ref` for connections; added
  `test_secret_ref_is_valid_for_a_real_uppercase_ulid_endpoint_id` as a regression test, and re-verified the full enqueue → worker-claim → signed
  deliver → receipt path live against a real endpoint (`ep_01M93GFXGTEGK9SA91R4QKPJX1`) with a local HTTP receiver inside the worker container: the
  delivered body matched a hand-written `{{tool_name}}`/`{{status}}`/`{{response}}` template exactly, with a valid `X-Datapilot-Signature`,
  `Idempotency-Key` and `X-Datapilot-Timestamp`. The SSRF block itself was not re-verified live (that one action was declined by the session's own
  safety controls, understandably, since it meant dialing a cloud-metadata address) - it relies on `tests/unit/notifications/test_webhook.py`'s
  existing, passing coverage of the exact same `_validate_url`/`HostNotAllowed` path, unchanged by this spec's refactor.

### Not verified
No integration test (`respx`/testcontainers) was written for the full enqueue-to-delivery path per the Test plan above; the live manual
verification above exercised it once against the real stack instead. `response_status` on `ToolWebhookDelivery` is never actually populated (`SendResult`
from `deliver_signed_webhook` doesn't carry the HTTP status code on success) - left as a nullable, currently-always-`null` field rather than
threading a status code through, since no acceptance criterion depends on it.
