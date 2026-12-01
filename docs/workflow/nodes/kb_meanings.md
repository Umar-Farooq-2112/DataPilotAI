---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
purpose: Node doc for `kb_meanings` (version 1), generated tables plus hand-written behavior.
---
# `kb_meanings` (version 1)

**Purpose:** One model call per table, producing plain-English meanings (R5).
**Category:** ai
**Side effects:** calls_model
**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` (SPEC-009) for write/approval nodes.

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
<!-- /generated -->

Example config (JSON):
```json
{}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| meanings | list[dict[str, Any]] | yes |  |  |  |
<!-- /generated -->

## Behavior
Implemented by the durable engine (SPEC-007); this spec only defines the config/output shape and
registers the node type.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| (defined in SPEC-007) | | |

## Cost
Calls a model at the configured tier.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
