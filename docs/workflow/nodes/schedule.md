---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `schedule` (version 1), generated tables plus hand-written behavior.
---
# `schedule` (version 1)

**Purpose:** Fires the workflow on a cron schedule.
**Category:** trigger
**Side effects:** none
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| cron | str | yes |  |  |  |
| timezone | str | no | 'UTC' |  |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "cron": "0 9 * * *",
  "timezone": "UTC"
}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| scheduled_for | datetime | yes |  |  |  |
<!-- /generated -->

## Behavior
The engine's scheduler polls `triggers` for due `schedule` rows under an advisory lock (SPEC-007) and starts one run per fire, with `scheduled_for` set to the cron-computed fire time (not wall-clock `now()`), so a late worker still reports the intended time.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| `invalid_cron` | no | rejected at validation time, before any run starts |
| `invalid_timezone` | no | rejected at validation time |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
