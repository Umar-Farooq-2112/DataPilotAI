---
status: approved
owner: core/notifications
last_reviewed: 2026-11-29
purpose: Implement the notify node with email, webhook and in-app channels, channel management, the notifications inbox and system event notifications.
---
# SPEC-010: Notifications

**Status:** approved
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
