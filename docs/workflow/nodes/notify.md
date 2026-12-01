---
status: implemented
owner: core/blocks
last_reviewed: 2026-11-30
purpose: Node doc for `notify` (version 1), generated tables plus hand-written behavior.
---
# `notify` (version 1)

**Purpose:** Sends a message over in-app, email or webhook.
**Category:** output
**Side effects:** sends_notification
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| root | InAppNotify \\| EmailNotify \\| WebhookNotify | yes |  | discriminator=channel |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "channel": "in_app",
  "title": "Follow-ups sent",
  "message": "Followed up on {{ find.row_count }} orders"
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| delivery_status | Literal[sent, queued, failed, captured] | yes |  |  |  |
| notification_id | str \\| null | no | None |  |  |
| channel | str \\| null | no | None |  |  |
| recipients | list[str] \\| null | no | None |  |  |
| rendered_title | str \\| null | no | None |  |  |
| rendered_message | str \\| null | no | None |  |  |
<!-- /generated -->

## Behavior
Renders `title`/`message` (template substitution, SPEC-006 R6; a missing path fails the step, `null` renders as
`""`). Builds an idempotency key from the channel, recipient/`channel_id` and the rendered content, then sends
through the matching `NotificationChannel` (`email`/`webhook`/`in_app`, SPEC-010 R1-R4) via `ctx.side_effect` —
the node itself never calls a channel or the network directly, only `ctx.db` (SPEC-010 R5). A `notifications` row
is always written for history, whatever the outcome. `email` with no `channel_id` uses the default SMTP settings
(`SMTP_*`; Mailpit locally); `webhook` always requires a stored `channel_id` (`GET/POST /v1/notification-channels`).

Delivery is **effectively once**: a crash between the send and the history-row commit may leave a receiver that
ignores `Idempotency-Key` seeing one duplicate after recovery, but the `notifications` table itself never gets a
second row for the same attempt (SPEC-010 R5; see `docs/engine/execution.md`'s delivery-guarantees section).

**Practice mode (SPEC-012 R6):** never sends. Renders the same template and returns `delivery_status: "captured"` with `channel`, `recipients` (email `to` / the webhook's `channel_id`) and the rendered `title`/`message`, so the practice report's "Messages" section (R7) can show exactly what would have gone out. No `notifications` row is written for a captured message.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| a `{{ path }}` cannot be resolved | no | fails with `validation_failed` and a clear message naming the path |
| delivery fails (SMTP error, or a webhook 5xx/timeout/connection error after its own 3 internal attempts) | no | the step fails with `notification_failed`; the `notifications` row already records `status=failed` (SPEC-010 R5) |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
