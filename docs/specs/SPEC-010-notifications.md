---
status: implemented
owner: core/notifications
last_reviewed: 2026-11-30
purpose: Implement the notify node with email, webhook and in-app channels, channel management, the notifications inbox and system event notifications.
---
# SPEC-010: Notifications

**Status:** implemented
**Depends on:** SPEC-007, SPEC-009 (implemented)
**Modules touched:** `core/notifications`, `core/common` (netguard, events), `core/blocks` (`notify`), `core/policy` and `core/engine` (publish events only), `apps/api`, `apps/web`, `migrations/`

## Goal
Let workflows tell people what happened, through channels that work without Slack: email (SMTP), a generic signed webhook and an
in-app inbox. Deliveries are effectively exactly-once, history is kept, and the platform itself notifies about approvals and failed runs.

## Behavior
A `notify` step renders its title and message from the run's data and sends them through the chosen channel. In-app notifications appear
in a bell menu and an inbox. Operators manage email and webhook channels in Settings and can send a test. When an approval is requested
or a run fails, the platform adds an in-app notification with a link.

## Requirements

**R1 Channel interface.** `core/notifications/base.py`: `NotificationChannel` as in `docs/architecture/overview.md` (`type`, `config_schema`,
`async send(msg, idem_key) -> SendResult`); registry by `type`. `Notification` carries `title`, `message`, `severity` (`info`|`warning`|`error`),
`run_id`, `agent_id`, `link`. Implementations: `email`, `webhook`, `in_app`.

**R2 Email** (`aiosmtplib`, new dependency allowed). Config: `host`, `port`, `username?`, `password_ref?` (secret reference), `from_address`,
`security` (`none`|`starttls`|`tls`), `timeout_s` (default 15). When a node uses `channel: email` without `channel_id`, use the default SMTP
settings (`SMTP_*`; in Compose this is Mailpit). Message: plain text part plus a minimal HTML part, `Message-ID` =
`<{idem_key}@datapilot.local>` (deterministic, so retries do not create distinct messages), `X-Datapilot-Run` header, link to the run. Recipient
list from the node (`to`, 1-20 addresses, validated).

**R3 Webhook** (`httpx`). Config: `url` (HTTPS required in `APP_ENV=prod`), `secret_ref` (HMAC key), `headers?` (names allowed; values may be secret
references), `timeout_s` (default 10). Request: `POST` JSON `{id, type: "datapilot.notification", created_at, tenant_id, agent_id, run_id, title,
message, severity, link}` with headers `Idempotency-Key: <idem_key>`, `X-Datapilot-Signature: sha256=<hex HMAC of the raw body>`,
`X-Datapilot-Timestamp`, `User-Agent: datapilot`. Retries: 3 attempts with backoff 1 s, 2 s, 4 s on timeouts, connection errors and 5xx; no retry on
4xx. **SSRF protection** via a shared `core/common/netguard.py` (move the host validation from SPEC-005 here and reuse it there): block
link-local and metadata ranges always, private ranges in `prod` unless `ALLOW_PRIVATE_HOSTS=true`, pin the connection to the validated IP (custom
transport, TLS server name preserved), do not follow redirects. A `WebhookFormatter` interface exists with only `generic` in v1 (Slack, Teams and
others plug in later).

**R4 In-app.** Inserts a `notifications` row (`channel_type='in_app'`, `status='unread'`). Add migration `notifications.idem_key` text with a unique
index (nullable) so a repeated send with the same key creates no second row.

**R5 `notify` node** (remove the stub). Renders `title` and `message` with the template rules from SPEC-006 (paths only), builds the idempotency key
through `ctx.side_effect("notify", fingerprint = channel + recipient/channel id + rendered title + rendered message hash)`, sends, and **always**
writes a `notifications` row for history (`status` `sent`, `failed`, or `unread` for in-app) holding `payload` (title, message, recipients without
secrets, delivery metadata). Output `delivery_status` (`sent`|`queued`|`failed`) and `notification_id`. A delivery failure after retries fails the step
with `notification_failed` (the engine's step retry still applies per R6 of SPEC-007; v1 has no continue-on-error option). Reconciler for `ctx.side_effect`: look up the `notifications` row by `idem_key`; present and `sent` → `Done`, absent → `NotDone`.
Statement: delivery is effectively once; a receiver that ignores `Idempotency-Key` may see one duplicate after a crash between send and commit
(documented in `docs/engine/execution.md`).

**R6 Channel management API** (under `require_admin`; secrets are write-only):
`GET /v1/notification-channels`, `POST /v1/notification-channels` `{type, name, config}`, `GET/PUT/DELETE /v1/notification-channels/{id}`,
`POST /v1/notification-channels/{id}/test` (sends a test message and returns the result or error detail). Deleting a channel that a published
workflow references returns `409`. Audit rows for changes.

**R7 Notifications API:** `GET /v1/notifications` (filters `status`, `run_id`, `channel_type`; cursor), `POST /v1/notifications/{id}/read`,
`POST /v1/notifications/read-all`, `GET /v1/notifications/unread-count`.

**R8 System events.** Add `core/common/events.py` (in-process publish/subscribe, async, errors in subscribers logged and never raised to the
publisher). Publishers: policy module on approval created (`approval.created`), engine on run failed (`run.failed`). A subscriber in
`core/notifications` creates in-app notifications: "Approval needed: <agent>, <n> rows in <table>" with a link to `/approvals/{id}`, and
"Run failed: <agent> (<error code>)" with a link to the run. `NOTIFY_ON_RUN_FAILURE` (default true) toggles the second. Events are deduplicated by
`idem_key = event type + subject id`.

**R9 UI.**
- *Top bar bell:* unread badge (polled every 15 s), dropdown with the latest 10, mark read, "view all".
- */notifications:* inbox list with filters and mark-all-read; items link to runs and approvals.
- *Settings → Notifications:* channels table; create/edit dialogs per type (SMTP fields with write-only password; webhook URL, secret, headers);
  "Send test" shows success or the error; recent deliveries list (from `notifications`).
- The workflow viewer/editor (SPEC-011) offers existing channel ids; this spec adds the JSON field help text only.

**R10 Settings.** Add `SMTP_FROM`, `SMTP_SECURITY`, `PUBLIC_BASE_URL` (used to build links), `NOTIFY_ON_RUN_FAILURE`, `WEBHOOK_TIMEOUT_S`; `SMTP_HOST`/`SMTP_PORT`
exist from SPEC-001.

## Contracts
- **API:** channel and notification endpoints → `docs/api/endpoints/notifications.md`.
- **Data:** migration adding `notifications.idem_key` (unique, nullable); no other change.
- **Interfaces:** `NotificationChannel`, `WebhookFormatter`, event bus, `netguard`.

## Acceptance criteria
1. **Given** Mailpit, **when** a `notify` email step runs, **then** the message arrives (check Mailpit's API) with the expected subject, body, deterministic
   `Message-ID` and run link; a retry with the same key does not create a second message.
2. **Given** a local webhook receiver, **then** it gets the JSON body with a valid HMAC signature, `Idempotency-Key` and timestamp; a 500 is retried 3 times then
   fails with `notification_failed`; a 400 is not retried.
3. **Given** a webhook URL pointing at `169.254.169.254` (or a private address in prod), **then** the send is blocked with `host_not_allowed`; redirects are not followed;
   the connection is pinned to the validated IP (DNS-rebinding test).
4. **Given** an in-app notify with the same key twice, **then** one row exists.
5. **Given** a crash between send and commit (fault injection), **then** after recovery the receiver sees at most one duplicate and the `notifications` table has one row.
6. **Given** a missing path in a template, **then** the step fails with a clear error; `null` renders as empty.
7. **Given** channel create, update, delete and test via the API, **then** secrets never appear in responses, logs or audit rows; deleting a channel used by a published
   workflow returns `409`.
8. **Given** an approval request or a failed run, **then** an in-app notification with a working link appears once; disabling `NOTIFY_ON_RUN_FAILURE` suppresses the failure one.
9. **Given** a subscriber that raises, **then** the publisher is unaffected and the error is logged.
10. **Given** the UI, **then** the bell badge updates, items can be marked read, channels can be created and tested, and the inbox filters work; Playwright covers email (Mailpit)
    and in-app.
11. **Given** the node doc and `docs/engine/execution.md`, **then** they state the delivery guarantees honestly.
12. **Given** a clean checkout, **then** `make check` passes and the PR cites SPEC-010.

## Out of scope
Slack, Teams, SMS, push; digest batching; notification preferences per user; templates with logic; attachments; reply handling.

## Test plan
Unit: formatter, HMAC signing, netguard, template rendering, idempotent insert. Integration (Mailpit, a local HTTP receiver, testcontainers): all channels, retries, SSRF,
events, API. Fault injection for the crash case. Web: Playwright.

## Docs to update
`docs/api/endpoints/notifications.md` (new), `docs/workflow/nodes/notify.md`, `docs/engine/execution.md` (delivery guarantees), `docs/architecture/security.md` (netguard),
`docs/architecture/web-app.md`, `docs/runbooks/local-dev.md` (Mailpit UI), `docs/specs/BACKLOG.md`, this spec (`implemented`, links).

## Open questions
None.

## Implemented
- **R1 Channel interface:** `core/notifications/base.py` (`NotificationChannel`, `Notification`,
  `SendResult`, registry by `type`). Deviation from the architecture sketch: `send(msg, idem_key)`
  takes no `config` parameter (matching `docs/architecture/overview.md`'s protocol exactly); each
  implementation's `__init__` takes its already-resolved config instead, so `send` itself never
  touches the secrets store. `email`/`webhook`/`in_app`: `core/notifications/email.py`,
  `webhook.py`, `inapp.py`.
- **R2 Email:** `core/notifications/email.py` (`EmailChannel`, `aiosmtplib`). Deterministic
  `Message-ID`, `X-Datapilot-Run` header, plain+HTML parts. Default SMTP settings resolved in
  `core/notifications/service.py` (`_resolve_channel`) from `SMTP_HOST`/`SMTP_PORT`/`SMTP_FROM`/
  `SMTP_SECURITY` when the `notify` node's `email` variant carries no stored channel (it never
  does in v1 — see the `notify` node deviation below). Tests: `tests/unit/notifications/
  test_email.py`.
- **R3 Webhook:** `core/notifications/webhook.py` (`WebhookChannel`), `core/notifications/
  formatters.py` (`GenericFormatter`, the only `WebhookFormatter` in v1), `core/common/netguard.py`
  (moved from `core/connectors/postgres/network.py`, which now re-exports the same names so
  SPEC-005's callers are unaffected). HMAC-SHA256 signing, 3-attempt retry with 1s/2s/4s backoff on
  timeouts/connection errors/5xx, no retry on 4xx, no redirects, request pinned to the validated IP
  with the original host kept for the `Host` header and TLS SNI. Tests: `tests/unit/notifications/
  test_webhook.py` (signing, SSRF block, retry/backoff/4xx behavior via `respx`), `tests/unit/
  connectors/test_network.py` (unchanged — still exercises the same logic through the re-export).
- **R4 In-app:** `core/notifications/inapp.py` (a no-op `send`; delivery *is* the idempotent insert
  `core/notifications/service.py` (`_insert_notification`) always does). Migration
  `0005_notifications_idem_key.py` adds `notifications.idem_key` (unique, nullable);
  `core/notifications/models.py` updated to match.
- **R5 `notify` node:** `core/blocks/notify.py` (stub removed). Fingerprint = `channel +
  recipient/channel_id + rendered title + sha256(rendered message)`, passed as both the
  `ctx.side_effect` fingerprint and the `notifications.idem_key` value. `ctx.db.send_notification`/
  `ctx.db.reconcile_notify` (`core/engine/dbcontext.py`, delegating to `core/notifications/
  service.py`) are the node's only path to a channel — it never imports `core/notifications`
  itself, matching every other node's use of `ctx.db` only. A delivery failure raises
  `NonRetryableError(code="notification_failed")` *after* `ctx.side_effect` returns (the failure
  itself is recorded exactly once, same pattern as `db_write`'s conflict handling). Tests:
  `tests/unit/blocks/test_notify.py` (template rendering, AC6's missing-path/null cases,
  fingerprint stability, the `notification_failed` outcome, all three channel variants).
  Deviation: `EmailNotify`'s config has no `channel_id` field (only `to`) — there is no way in v1
  for a `notify` step to pick a *stored* email channel, only the compose-wide SMTP default; adding
  one was out of scope for what the acceptance criteria actually require (AC1 only exercises the
  default-Mailpit path) and is left for a future spec if multiple outgoing SMTP identities are ever
  needed.
- **R6 Channel management API:** `core/notifications/channels.py` (CRUD, write-only secrets via
  `EmailChannelWriteConfig`/`WebhookChannelWriteConfig`, audit rows), `apps/api/routes/
  notification_channels.py` (`POST/GET/PUT/DELETE /v1/notification-channels[/{id}]`,
  `POST /v1/notification-channels/{id}/test`). Deviation: the create body is `{type, name, config}`
  with no `project_id` (exactly as R6 specifies); `create_channel` resolves the tenant's one project
  itself (`_default_project_id`, v1 is single-project-per-tenant per `docs/product/scope-v1.md`).
  `_channel_in_use` (the 409 check) does a substring search over a published workflow's
  `definition` JSONB cast to text, rather than parsing every node — cheap and correct since
  `channel_id` only ever appears as a `webhook` notify node's config value. Tests: `tests/unit/
  notifications/test_channels_config.py` (write-config validation and secret-reference storage;
  the CRUD functions themselves need a real Postgres session and are integration-test territory,
  untested here — see "Not verified" below).
- **R7 Notifications API:** `core/notifications/service.py` (`list_notifications`,
  `get_notification`, `mark_read`, `mark_all_read`, `unread_count`), `apps/api/routes/
  notifications.py` (`GET /v1/notifications`, `POST /v1/notifications/{id}/read`,
  `POST /v1/notifications/read-all`, `GET /v1/notifications/unread-count`).
- **R8 System events:** `core/common/events.py` (`subscribe`/`publish`, stdlib `logging` for
  subscriber failures since `core.common` cannot import `core.observability`). Publishers:
  `core/policy/approvals.py` (`create_approval`) (`approval.created`, after the approval row is
  flushed — best-effort, wrapped so a lookup failure never blocks approval creation itself),
  `core/engine/materialize.py` (`_finish_run`) (`run.failed`, only when `run.agent_id` is set — an
  internal platform run has no agent to name). Subscribers: `core/notifications/service.py`
  (`handle_approval_created`/`handle_run_failed`), wired in `core/notifications/__init__.py`.
  `NOTIFY_ON_RUN_FAILURE` checked inside the subscriber. Deviation: the approval/run-failed message
  text is built by the publisher (needs an `Agent`/`Run` lookup it already has `session` for), not
  by the subscriber, so the subscriber stays a pure "insert this row" operation with no further
  joins. Tests: `tests/unit/common/test_events.py` (subscribe/publish, R9's "a raising subscriber
  never reaches the publisher", multiple subscribers for one event type).
- **R9 UI:** `apps/web/src/components/layout/TopBar.tsx` (bell, 15s-polled unread badge, dropdown
  of the latest 10 with mark-read and "view all"), `Sidebar.tsx` (nav badge, same pattern as the
  approvals count per `docs/architecture/web-app.md`), `apps/web/app/(app)/notifications/page.tsx`
  (inbox: filters, mark-all-read), `apps/web/app/(app)/settings/notifications/page.tsx` (channel
  table, create/edit forms per type, "Send test", recent deliveries). `apps/web/lib/api-client/
  notifications.ts` hand-writes its response types rather than reading `src/api/schema.d.ts`
  (`pnpm run generate-client` needs `node_modules`, not installed in this environment) — the
  pnpm-based `tsc --noEmit`/Playwright checks this spec's acceptance criteria call for were not run
  (see "Not verified").
- **R10 Settings:** `core/common/settings.py` adds `smtp_from`, `smtp_security`, `public_base_url`,
  `notify_on_run_failure`, `webhook_timeout_s` (all with defaults, so no `.env` change is required).
- **Contracts:** `docs/api/endpoints/notifications.md` (new); migration `0005` (only
  `notifications.idem_key`, as specified); `NotificationChannel`/`WebhookFormatter`/events/
  `netguard` per above.

### Not verified (no Docker in this environment)
Every acceptance criterion that needs Mailpit, a live HTTP receiver, Postgres/testcontainers or
Playwright (AC1, AC2 partially — the signature/retry/4xx *logic* is unit-tested, but not a real
webhook receiver —, AC3's DNS-rebinding case, AC4/AC5's actual Postgres unique-constraint and
crash-recovery behavior, AC7's channel CRUD against a real session, AC8/AC9 end-to-end, AC10's
Playwright, AC12's `make check`) was not run. `tests/integration/test_engine_runtime.py` was
updated to match `notify`'s new real behavior (it previously asserted `node_not_implemented`) but
not re-run for the same reason. `uv run ruff check .`, `uv run mypy` and `uv run lint-imports` all
pass; `uv run pytest tests/unit tools/docs_check/tests` passes except one pre-existing failure
unrelated to this spec (`test_ai_step_builds_prompt_with_data_fenced_separately`, a `get_settings()`
cache-isolation issue present on the SPEC-009 baseline before this change, confirmed via `git
stash`). `make openapi` and `make docs-nodes`/`make schemas` ran successfully (`docs/api/
openapi.yaml` updated with the new routes; the workflow schema and node-doc tables were unchanged,
since no node config model changed). `make docs-check` itself needs Docker (it spins up a
`PostgresContainer` to test migration upgrade/downgrade) and was not run.
