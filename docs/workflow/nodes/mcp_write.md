---
status: implemented
owner: core/blocks
last_reviewed: 2026-12-01
purpose: Node doc for `mcp_write` (version 1), generated tables plus hand-written behavior.
---
# `mcp_write` (version 1)

**Purpose:** Runs one MCP write tool statement (INSERT, UPDATE or DELETE), scoped to the endpoint's tables.
**Category:** data
**Side effects:** writes_database
**Policy hooks:** `MCP_WRITE_RULES` (`core/policy/rules.py`), used instead of `DEFAULT_RULES` for
this node's proposals: no `RowLimit`, DELETE allowed, optional `MCP_WRITE_ROW_LIMIT` cap
(SPEC-022 R8); see
`docs/architecture/mcp.md` (SPEC-013) and `docs/engine/policy-approvals-undo.md` (SPEC-009).

## Config
<!-- generated:config -->
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| sql | str | yes |  | MinLen(min_length=1) |  |
| params | dict[str, Any] | no |  |  |  |
| allowed_tables | tuple[str, Ellipsis] | no |  |  |  |
| param_refs | dict[str, ParamRef] | no |  |  |  |
| approval | str | no | 'always' | pattern='^(auto\|always\|auto_if_rows_under:\\d+)$' |  |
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
| written_keys | list[dict[str, Any]] | no |  |  |  |
<!-- /generated -->

## Behavior
Internal (SPEC-007 R14: excluded from `GET /v1/nodes`, rejected in user-authored workflows).
Backs every MCP write tool call (SPEC-013 R7): `ctx.db.propose_write` validates `sql` with
`allowed_tables` restricted to the calling endpoint's table scope (never the connection's full
schema), previews it, and evaluates policy with `MCP_WRITE_RULES` (no `RowLimit`, DELETE allowed;
rows are capped only when `MCP_WRITE_ROW_LIMIT` is set), then the tool's `approval` setting
(`auto`, `always`, `auto_if_rows_under:N` with `N >= 1`). `allow` applies immediately (inside `ctx.side_effect`, exactly
once, with an `undo_log` entry); `approve` creates an `approvals` row and suspends the step
(`ctx.suspend`) until a human decides in the Datapilot UI, which shows the MCP endpoint and tool
as the write's origin; `block` fails the step with `policy_blocked` and the blocking reasons. A
write conflict at apply time (the affected rows changed since the preview) re-evaluates policy
with the fresh preview and retries, exactly like `db_write` (SPEC-009 R6.2). With no row cap set,
a very large `auto` write holds every affected row in memory for its preview and writes one
`undo_log` entry per row.

Multi-statement tools (SPEC-022): each statement is its own node (`write_1` ... `write_N`).
`param_refs` maps a placeholder to `{node, column}`; before proposing, the node takes that value
from the referenced earlier node's `written_keys`, which must hold exactly one row containing
`column`, otherwise it fails closed with `ambiguous_step_reference` and writes nothing. Resolution
happens only on the first run; an approval resume uses the params stored in the approval.
`written_keys` (primary keys of the rows the step wrote, from its `undo_log` entries) is part of
the output; `affected_rows` falls back to its length after crash recovery. See
`docs/specs/SPEC-022-multi-statement-write-tools.md`.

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
