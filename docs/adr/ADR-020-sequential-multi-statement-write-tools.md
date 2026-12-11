---
status: draft
owner: core/channels/mcp
last_reviewed: 2026-12-11
purpose: Decision record for how MCP write tools run several statements (sequential, not atomic), pass keys between them, and show effect flags instead of hitting forced limits.
---
# ADR-020: multi-statement write tools run as chained steps, not one transaction

**Status:** accepted (owner, 2026-12-11)
**Amended 2026-12-12:** user-facing undo was removed (ADR-022); the undo statements below are historical. `written_keys` still reads the internal `undo_log` record.
**Date:** 2026-12-11
**Decided in:** SPEC-022

## Context
Real tasks need more than one write ("create an order, then its line items"). An MCP write tool
was exactly one `UPDATE` or `INSERT`. We also wanted deletes, and the owner did not want the
platform to force approvals or row caps on tool owners.

## Decision
- **Sequential, not atomic.** One tool call is one durable run with one `mcp_write` node per
  statement (`write_1` ... `write_N`; a single-statement tool keeps node `write`). Each statement
  gets its own validation, policy decision, preview, approval, apply and undo log. If statement k
  fails, statements before it stay applied; the result says so and gives the `run_id`. Undo is per
  step, in reverse order.
- **Value passing is limited.** A later statement may use a primary-key value of the single row an
  earlier statement wrote (`param_refs`, read from the undo log through `ctx.db.written_keys()`).
  Zero or more than one row fails closed with `ambiguous_step_reference`.
- **Effect flags instead of forced limits.** Code (never the LLM) computes kinds, tables written,
  multi-statement, multi-row, cascade targets and `undo: full|partial`, and shows them in the API,
  the UI and the MCP tool description. Approval is the owner's per-tool choice (`auto`, `always`,
  `auto_if_rows_under:N`).
- **MCP has its own rule set.** `MCP_WRITE_RULES` has no `RowLimit` and allows `DELETE` (with a
  `WHERE`); the row cap is the optional setting `MCP_WRITE_ROW_LIMIT`. `DEFAULT_RULES` for agent
  workflows keep `RowLimit` and still block `DELETE`.
- **No cascade capture.** Rows changed by `ON DELETE CASCADE`/`SET NULL`/`SET DEFAULT` are not
  recorded for undo; the tool is flagged `undo: partial` instead.

## Consequences
- Reuses every existing single-statement check; no new connector primitive.
- A half-finished call is possible and must be explained (R9 results do this).
- Undoing a parent before its child conflicts safely ("undo the later steps first").
- Tool owners can create tools with no approval and no cap; visibility is the safeguard.
- Cascades are not restorable by undo.

## Alternatives considered
- **One database transaction for all statements.** All-or-nothing, but needs a new connector
  primitive and an undo redesign. Kept as a follow-up (`docs/specs/BACKLOG.md`).
- **Expose user workflows as tools.** More indirection and a second place to validate SQL.
- **Single statements only, with forced limits.** Cannot do parent-then-child writes.

**Reversal criteria:** an owner need for all-or-nothing writes, or cascade undo, reopens this.
