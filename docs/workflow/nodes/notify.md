---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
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
Renders `title`/`message` (template substitution, R6) and sends over the chosen `channel` through the matching `NotificationChannel` (SPEC-010), with an idempotency key so a retried step never double-sends.

**Practice mode (SPEC-012 R6):** never sends. Renders the same template and returns `delivery_status: "captured"` with `channel`, `recipients` (email `to` / the webhook's `channel_id`) and the rendered `title`/`message`, so the practice report's "Messages" section (R7) can show exactly what would have gone out. No `notifications` row is written for a captured message.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| delivery fails (SMTP/webhook error) | yes | retried by the notifications module; `delivery_status` ends `failed` after retries are exhausted (SPEC-010) |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
