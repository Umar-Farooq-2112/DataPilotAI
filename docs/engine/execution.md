---
status: approved
owner: core/engine
last_reviewed: 2026-11-28
purpose: How runs execute durably: queue, leases, retries, idempotency, scheduling, approvals and the chaos test.
---
# Durable execution

Every run is a row, every step is a row, and workers claim steps from Postgres. A crash loses
nothing and repeats nothing. Design choice: [ADR-003](../adr/ADR-003-own-durable-engine.md).

## Lifecycle
- **Run:** `queued → running → (waiting_approval ↔ running) → succeeded | failed | cancelled`.
- **Step:** `pending → running → succeeded | failed | skipped | waiting_approval`.
- Starting a run materializes the first steps from the workflow graph into `steps` and `step_queue`.
  Completing a step, in **one transaction**, writes its output, updates its status and enqueues the
  next steps (including `for_each` expansion).

## Claiming and leases
```sql
-- worker claims one ready step
WITH next AS (
  SELECT step_id FROM step_queue
  WHERE lease_owner IS NULL AND ready_at <= now()
  ORDER BY priority DESC, ready_at
  FOR UPDATE SKIP LOCKED LIMIT 1
)
UPDATE step_queue q SET lease_owner = :worker_id, lease_expires_at = now() + interval '30 seconds'
FROM next WHERE q.step_id = next.step_id RETURNING q.step_id;
```
- The worker heartbeats every 10 s to extend its lease.
- A reaper (inside each worker) releases expired leases so another worker re-runs the step.
- Steps load their input from the checkpoint, never from memory.
- Target: a step held by a dead worker resumes within 30 s.

## Retries
Per error class: transient errors retry with exponential backoff (2 s, 4 s, 8 s, capped at 60 s),
default 3 attempts; non-retryable errors fail the step; policy blocks and validation errors are never
retried. Model errors follow [the LLM error table](../llm/interface.md).

## Exactly-once side effects
`ctx.side_effect(idem_key, fn)`:
1. `idem_key = hash(run_id, step_id, item_index, action fingerprint)`.
2. Insert a `side_effects` row with status `started` (unique `idem_key`). If a `done` row exists,
   return its stored result without running `fn`.
3. Run `fn`, then mark the row `done` with the result.

What is guaranteed:
- **Database writes:** exactly once. The write, its `undo_log` rows and the `done` side-effect row are
  committed in one customer-database transaction plus an idempotency check keyed by `idem_key`
  (a marker row in the customer transaction or a lookup before commit; SPEC-009 picks the mechanism
  and documents it in `docs/engine/policy-approvals-undo.md`).
- **Notifications:** effectively once. Webhooks send `Idempotency-Key`; emails set a deterministic
  `Message-ID`. A receiver that ignores keys may see a duplicate after a crash between send and
  checkpoint; this is documented behavior.

## Scheduler
- Runs inside the worker. Only one worker fires schedules at a time, using
  `pg_try_advisory_lock(<constant key>)`; others retry the lock every few seconds.
- Firing a schedule creates a run with `runs.idempotency_key = hash(trigger_id, scheduled_for)`
  (unique), so a double fire or restart cannot create two runs for the same time.
- Missed schedules while the system was down: fire once on startup if within a grace window (default
  10 minutes), otherwise skip and log.

## Approvals and waiting
A step that needs approval is set to `waiting_approval`, its lease is released (no worker is held),
and an `approvals` row is created. The decision enqueues the step again. Default timeout 7 days.

## Cancellation and limits
Cancelling a run marks it `cancelled` and drops its pending queue rows; a running step finishes its
current attempt but its result is ignored. Per-run maximum duration default 1 hour; per-step timeouts
come from node config. `budget.max_usd_per_run` is logged in v1.

## Performance and chaos targets
| Target | Value |
| --- | --- |
| Engine overhead per step (p95), excluding node work | < 10 ms |
| Recovery after a worker dies | < 30 s |
| Lost runs under chaos | 0 |
| Duplicate database side effects under chaos | 0 |

**Chaos test** (`tests/chaos/`): start 1,000 runs of a 6-step workflow (read, transform, `ai_step` on
the `fake` provider, write, webhook to a local receiver, notify) across 4 workers; `SIGKILL` a random
worker every 2–5 seconds and restart it. Assert: every run reaches `succeeded`; each database write
happened exactly once (row counts and `side_effects`); the webhook receiver saw each idempotency key at
least once and de-duplicated by key to exactly 1,000 unique keys; no step is stuck past 60 s.
