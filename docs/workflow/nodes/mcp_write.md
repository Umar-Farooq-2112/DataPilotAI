---
status: implemented
owner: core/blocks
last_reviewed: 2026-12-01
purpose: Node doc for `mcp_write` (version 1), generated tables plus hand-written behavior.
---
# `mcp_write` (version 1)

**Purpose:** Runs one MCP write tool's UPDATE or INSERT, scoped to the endpoint's tables.
**Category:** data
**Side effects:** writes_database
**Policy hooks:** `McpWritePolicy` (`core/policy/rules.py`), added only for this node's proposals,
alongside every `DEFAULT_RULES` write-safety rule (SPEC-009 R2); see
`docs/architecture/mcp.md` (SPEC-013) and `docs/engine/policy-approvals-undo.md` (SPEC-009).

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| sql | str | yes |  | MinLen(min_length=1) |  |
| params | dict[str, Any] | no |  |  |  |
| allowed_tables | tuple[str, Ellipsis] | no |  |  |  |
| approval | str | no | 'always' | pattern='^(always\|auto_if_rows_under:\\d+)$' |  |
<!-- /generated -->

Example config (JSON):
```json
{
  "sql": "UPDATE public.orders SET status = :status WHERE order_id = :order_id",
  "params": {
    "order_id": "ord_1",
    "status": "shipped"
  },
  "allowed_tables": [
    "public.orders"
  ],
  "approval": "always"
}
```

## Inputs
None: `mcp_write` is the only node of its code-built, single-node run (`core/channels/mcp/
execute.py`'s `start_write_tool`) - its `config.params` are already-bound call arguments, not a
path reference to another node's output.

## Outputs
<!-- generated:outputs -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| affected_rows | int | yes |  |  |  |
| undo_ref | str \\| null | no | None |  |  |
<!-- /generated -->

## Behavior
Internal (SPEC-007 R14: excluded from `GET /v1/nodes`, rejected in user-authored workflows).
Backs every MCP write tool call (SPEC-013 R7): `ctx.db.propose_write` validates `sql` with
`allowed_tables` restricted to the calling endpoint's table scope (never the connection's full
schema), previews it, and evaluates policy with `McpWritePolicy` added alongside the normal
`DEFAULT_RULES` - a hard cap at `WRITE_ROW_LIMIT_APPROVE` regardless of the tool's own
`write_policy`/`approval` setting. `allow` applies immediately (inside `ctx.side_effect`, exactly
once, with an `undo_log` entry); `approve` creates an `approvals` row and suspends the step
(`ctx.suspend`) until a human decides in the Datapilot UI, which shows the MCP endpoint and tool
as the write's origin; `block` fails the step with `policy_blocked` and the blocking reasons. A
write conflict at apply time (the affected rows changed since the preview) re-evaluates policy
with the fresh preview and retries, exactly like `db_write` (SPEC-009 R6.2).

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| `policy_blocked` | no | Step fails; `core/channels/mcp/execute.py` maps this to the MCP tool's `blocked` status. |
| `approval_rejected` | no | Step fails after a human rejects the approval. |
| `approval_expired` | no | Step fails after the approval's timeout elapses unanswered. |

## Cost
No model calls.

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
