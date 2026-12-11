---
status: implemented
owner: core/engine
last_reviewed: 2026-11-29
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
`ctx.side_effect(kind, fingerprint, fn, *, reconcile=None)` (`core/engine/sideeffects.py`):
1. `idem_key = sha256(run_id, step_id, item_index, kind, fingerprint)`.
2. Look up the `side_effects` row by `idem_key`. If it is `done`, return its stored result without
   running `fn`. If it is `started` (a previous attempt died mid-effect) and a `reconcile` callback
   was given, call it: `Done(result)` marks it done and returns that result; `NotDone` falls through
   to run `fn`; `Unknown` (or no `reconcile` at all) fails the step with `side_effect_unknown`
   rather than risk repeating the effect. If no row exists yet, insert one with status `started`
   (`idem_key` is unique; a race inserting the same key is treated as "found it").
3. Run `fn`, then mark the row `done` with the result.

The `started`→`done` transition is two separately committed transactions (not the step's own
completion transaction, since `fn` may call out to something slow or external), which is exactly
what makes the crash-between-them case real and why `reconcile` exists. SPEC-009 (`db_write`) and
SPEC-010 (`notify`) each supply a reconciler.

What is guaranteed:
- **Database writes:** exactly once. The write, its internal `undo_log` rows and the `done` side-effect row are
  committed in one customer-database transaction plus an idempotency check keyed by `idem_key`
  (a marker row in the customer transaction or a lookup before commit; SPEC-009 picks the mechanism
  and documents it in `docs/engine/policy-approvals-undo.md`).
- **Notifications:** effectively once (SPEC-010 R5). `fn` sends over the channel, then writes the
  `notifications` history row in its own committed transaction — durable the instant the send
  succeeds, before `ctx.side_effect`'s own `started`→`done` transition happens. If the process dies
  between the send and that row's commit, the retried attempt's `reconcile` looks the row up by
  `idem_key` (the same fingerprint `ctx.side_effect` was called with): present and `sent`/`unread`
  -> `Done` (the step resumes with the recorded outcome, nothing resent); absent -> `NotDone` (`fn`
  genuinely never ran, safe to call again). The only real duplicate-delivery window is a crash
  *during* the send itself, before that row could even be attempted: webhooks send
  `Idempotency-Key` and a receiver that honors it sees no duplicate; emails set a deterministic
  `Message-ID` for the same reason. A receiver that ignores both may see one duplicate after such a
  crash — this is documented, accepted behavior (SPEC-010 R5's "effectively once" statement), not a
  bug; the `notifications` table itself never ends up with a second row for the same attempt either
  way (`idem_key` is a unique column).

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

**Chaos test** (`tests/chaos/`): start `CHAOS_RUN_COUNT` runs (1,000 in the nightly job; 20 by
default, for a quick smoke run) of a short, deterministic workflow (`transform` → `condition` →
`_test_effect`, R18) across 4 real worker processes; `SIGKILL` a random worker every 2–5 seconds and
restart it. Assert: every run reaches `succeeded`; `_test_effect`'s side effect happened exactly
once per run (`test_effects` row count); no step is stuck past 60 s. `db_write` and `notify` are
real nodes now (SPEC-009, SPEC-010), each with its own reconciler as described above, but the
originally sketched 6-step read/write/webhook/notify chaos chain itself is not yet in this test —
extending `tests/chaos/` to exercise it (needs a running Postgres and a receiver to SIGKILL against)
is left as follow-up work, not part of either spec's acceptance criteria.

## Implementation notes (SPEC-007)
- **Polling only.** The `LISTEN`/`NOTIFY` wake-up this doc's design allowed for is not
  implemented; workers poll every 500 ms, which the design explicitly permits ("polling alone must
  be correct").
- **One `steps` row per step, not per attempt.** `steps.attempt` is the step's *current* attempt
  number; every attempt (including `lease_expired` ones) gets its own `step_attempts` row for the
  same `step_id`, so AC5's "three `step_attempts` rows" means three rows, one `steps` row.
- **Suspension state lives on `steps` directly** (`suspend_kind`, `suspend_ref`,
  `suspend_expires_at`, `signal_payload`), not a separate table: the generic primitive underneath
  SPEC-009's `approvals` table.
- **`for_each`'s accumulator** is kept on the `for_each` step's own `output` column
  (`{"items": [...], "results": [...]}`) between the loop starting and the `done` edge firing;
  static validation only ever exposes `results` on that node id, so the extra `items` key is
  inert and never reachable from a workflow's own expressions.
- **The scheduler's advisory lock** is held on one dedicated `AsyncConnection` for the worker
  process's lifetime (`apps/worker/main.py`'s `scheduler_loop`), since Postgres advisory locks are
  session-scoped — losing that connection (or the process) releases it automatically.
