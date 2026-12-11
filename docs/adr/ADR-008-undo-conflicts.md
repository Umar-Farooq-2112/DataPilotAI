---
status: approved
owner: architecture
last_reviewed: 2026-11-30
purpose: Record the decision on how undo handles rows that changed after the agent's write.
---
# ADR-008: undo conflicts — skip and report, not forced undo

**Status:** accepted · **Date:** 2026-11-30
**Superseded:** user-facing undo removed 2026-12-12 by owner decision (ADR-022).
**Decided in:** SPEC-009

## Context
A write the platform applied can have its rows changed again afterwards — by a person, another
agent run, or an application outside Datapilot entirely. Undo then faces a choice for each
affected row: restore it to the recorded `before` value regardless of what it holds now (a
**forced** undo), or only restore it if it still holds exactly the recorded `after` value, and
otherwise leave it alone and report the discrepancy.

## Decision
Undo is **compare-and-set, never forced**. Each `undo_log` entry restores only if the row's
current value equals the entry's `after` image (a row-level optimistic lock); a row that no
longer matches is skipped and reported as `conflict` with its primary key, and the rest of the
batch still proceeds. Forced undo is out of scope for v1.

## Consequences
- Undo can never silently clobber a change nobody asked it to touch — the single property the
  rest of this spec's safety story (preview, approval, exactly-once apply) depends on carrying
  through to undo as well.
- An operator can end up with a **partial** undo (some rows `undone`, some `conflict`): R8's `GET
  /v1/steps/{id}/undo` plan and the undo result both report counts per status plus the
  conflicting primary keys, so this is visible, not silent.
- A genuine need to force-revert a conflicting row is a deliberate, separate, audited action a
  later spec can add (`docs/specs/BACKLOG.md`); v1 never does it implicitly.
- Undo of undo (re-applying the original write after an undo) is likewise out of scope; an
  operator who wants that re-runs the agent.

## Alternatives considered
- **Forced undo** (always write the `before` value): rejected — it can overwrite an unrelated,
  legitimate change made after the agent's write, which is exactly the kind of silent data loss
  this whole spec exists to prevent.
- **Forced undo with a warning, no block:** rejected for the same reason; a warning after the
  fact does not undo the overwrite.
- **Refuse the entire undo if any row conflicts:** rejected — it would block undoing the rows
  that *are* still safe to revert just because one other row isn't, which is strictly worse for
  the operator than a precise per-row report.
