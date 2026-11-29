---
status: approved
owner: architecture
last_reviewed: 2026-11-30
purpose: Record the decision on approval timeouts and what happens at expiry.
---
# ADR-009: approval timeouts and what happens at expiry

**Status:** accepted · **Date:** 2026-11-30
**Decided in:** SPEC-009

## Context
An approval a person never acts on cannot wait forever: a stuck step pins a run (and, for
`db_write`, a decision about customer data) in limbo indefinitely. Something has to end the wait,
and two different nodes need different behavior at that point: a blocked `db_write` has no safe
default action (applying an un-reviewed write would defeat the whole feature), but a generic
`approval` node's workflow author may want the run to continue down a "no answer" path instead of
always failing.

## Decision
Every approval gets an `expires_at` (`APPROVAL_DEFAULT_TIMEOUT`, default 7 days, or the node's own
`timeout`). The scheduler leader marks overdue `pending` approvals `expired` every tick,
independently of (but at the same wall-clock deadline as) the engine's own generic step-suspend
timeout (SPEC-007 R9), which signals the waiting step `{"timeout": true}`.
- `db_write` always fails the step on expiry (`approval_expired`); there is no safe automatic
  default for an unreviewed data write.
- The `approval` node's `on_timeout` setting decides: `reject` (default) fails the step the same
  way; `expire` instead lets the run continue with output `{"decision": "expired"}`.

## Consequences
- A workflow author who wants "no answer within N hours means proceed anyway" writes
  `on_timeout: expire` on an `approval` node feeding a `condition`; a workflow that must never
  guess what a silent reviewer would have said keeps the `reject` default.
- `db_write` offers no such setting at all, which is itself a guardrail: nobody can configure "no
  answer means apply the write."
- Two independent timeout checks (the approvals table and the step's own suspend-timeout) read
  off the same `expires_at`/timeout value but are not transactionally linked; a narrow window
  where one has fired and not the other is possible (the API already shows `expired`, or the step
  has already resumed and not yet shown it) and self-heals on the next scheduler tick.

## Alternatives considered
- **A single shared timeout mechanism that also understands `approvals` rows:** rejected —
  it would make the generic, already-tested step-suspend/timeout primitive (used by every
  suspending node, not just these two) aware of one specific table, coupling a generic engine
  concern to one policy feature.
- **`db_write` also configurable with `on_timeout: expire`-equivalent ("apply anyway"):**
  rejected outright — applying a write nobody reviewed on a timer is the one thing this spec is
  built to prevent.
- **No default timeout (approvals wait forever unless the node sets one):** rejected — an
  abandoned workflow would otherwise hold a run (and, for practice/testing, a worker slot or an
  operator's attention) indefinitely with no recovery path.
