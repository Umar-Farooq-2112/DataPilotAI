---
status: approved
owner: architecture
last_reviewed: 2026-12-12
purpose: Record the owner decision to remove user-facing undo, what was removed, and what stays as an internal write record.
---
# ADR-022: remove user-facing undo

**Status:** accepted (owner, 2026-12-12). Supersedes ADR-008 and ADR-019 (undo mechanics).
**Date:** 2026-12-12
**Decided in:** a conversation with the owner (amends SPEC-009 and SPEC-022)

## Context
Undo (SPEC-009 R8: compare-and-set restore per step, plus the order guard added in SPEC-022 R13)
was meant as a safety net. The owner decided it is not wanted: it must not be a product feature,
and it must not block or influence tool creation. In practice its limits (cascades not restorable,
out-of-order refusals, "Undo partial" flags, a fail-closed rule that reported unknown foreign keys
as cascades) added confusing flags and rules without being relied on.

## Decision
Remove everything user-facing and the behavior built around undoing:
- API: `GET /v1/steps/{id}/undo`, `POST /v1/steps/{id}/undo`, `apps/api/routes/undo.py`,
  `docs/api/endpoints/undo.md`; run detail no longer returns a per-step undo summary.
- Service: `core/undo/` (plan, apply, order guard), `UNDO_BATCH_SIZE`, and the undo tests
  including the undo-mid-batch chaos boundary.
- Effects: `ToolEffects.undo` and the "Undo partial/full" flag and badge. A stored `undo` key in
  old endpoint scopes is ignored on load. A foreign key with an unknown `on_delete` (old snapshot)
  is no longer reported as a cascade.
- UI: the run-step Undo button and dialog. Outputs: `undo_ref` / `undo_step_id`. The MCP failure
  message no longer says "undo them from run ...".

## What was kept
The `undo_log` table, the `UndoLogEntry` model and its recording in the same transaction as each
write (`apply_write`'s `before_commit`), unchanged and not renamed (no migration). It is now an
internal per-write record. It is still needed for: `ctx.db.written_keys()` (passes a generated key
between the statements of a multi-statement MCP tool via `McpWriteOutput.written_keys`),
`reconcile_write` after a crash, and the practice-run report. The validator still rejects
`INSERT ... ON CONFLICT` and primary-key `UPDATE`s: the record has no before-image for them.

## Consequences
- After a wrong write there is no restore in the product; operators restore from the customer's
  own backups. Approval, preview and rules remain the only guards before a write.
- Docs and specs that describe undo are marked as removed (SPEC-009, SPEC-022) or amended.
- The `undo_log` columns `undo_status` and `undone_at` are now unused by code (they stay at their
  defaults).

## Alternatives considered
- Keep undo but hide it: leaves dead, untested code and flags. Rejected.
- Drop the `undo_log` table: breaks `written_keys` and crash reconciliation. Rejected.

## Reversal criteria
Reopen if the owner needs restore after wrong writes (for example a customer incident that backups
cannot answer quickly), or if all-or-nothing multi-statement writes are added, which would be the
better tool for the same need.
