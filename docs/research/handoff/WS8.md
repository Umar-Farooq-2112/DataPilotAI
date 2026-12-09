---
status: draft
owner: research
last_reviewed: 2026-12-10
purpose: WS8 handoff - the fault-injection matrix has now actually run (section 8): 5/5 boundaries pass, after fixing one real production bug (undo's compare-and-set) and four test-harness-only bugs found along the way.
---
# WS8 handoff: safe execution - fault-injection matrix

**Status up front:** per the primer's owner-delegated decision (2026-12-08), this workstream's
output is `tests/chaos/test_fault_injection_matrix.py`, a direct extension of the already-accepted
`tests/chaos/test_chaos.py` pattern, one test per step-boundary kind. It is `pytest.mark.skipif` on
`sys.platform == "win32"` exactly like `test_chaos.py` already is - `SIGKILL`/process-group
semantics are POSIX-only, so it never ran on this Windows host directly. **Update (2026-12-10):**
run for real anyway, via a throwaway Linux container with the host's Docker socket mounted in (so
`testcontainers` could still spin up nested Postgres/Redis) - see section 8 for exactly how, and
for the real results: all 5 boundaries pass, but only after finding and fixing one genuine
production bug (`core/undo/service.py`'s compare-and-set, section 8) and four bugs in the test
harness itself (not production code - each named precisely in section 8, not glossed over).
Sections 1-7 below are the original, pre-execution write-up and are kept as-is for the historical
record of what was planned before anything ran; section 8 is the actual result.

## 1. What changed
- Added `tests/chaos/test_fault_injection_matrix.py`: five tests, one per step-boundary kind (see
  section 2), each spawning real `python -m apps.worker.main` processes against testcontainers
  Postgres+Redis (same infrastructure as `test_chaos.py`), seeding a short deterministic workflow
  or a directly-seeded queue row, polling real engine state to land a `SIGKILL` as close as
  achievable to the target boundary, then asserting the three named invariants (no lost run, no
  duplicate side effect, undo fidelity where applicable).
- Added a test-only field to `core/blocks/testing.py`'s `_test_effect` node:
  `delay_after_effect_seconds` (default `0.0`), which sleeps *after* the real effect row commits
  but *before* `ctx.side_effect` marks the idem key `"done"`. This gives boundary (b)'s test a
  deterministic window to poll for and kill inside, instead of relying on wall-clock luck. Gated
  the same way every other field on this node already is (`_test_only()` raises outside
  `APP_ENV=test`); it does not touch `core/engine/sideeffects.py`'s actual idempotency logic.
- No other production code changed. No idempotency-key, undo, or webhook-delivery logic was
  modified.
- Updated `docs/research/RESEARCH_PLAN.md`'s traceability matrix (section 7), "Safe execution" row:
  now reads "matrix built, not yet executed" rather than "not started".

## 2. Why (boundary kinds, confirmed against the actual code)
Read first: `core/engine/runner.py` (`execute_claimed_step`, `claim_step`), `core/engine/
sideeffects.py` (`SideEffectRunner`), `core/channels/mcp/webhooks.py` (`claim_delivery`,
`deliver_one`, `enqueue_deliveries`), `core/undo/service.py` (`apply_undo`). The primer's
candidate list (claim/pre-effect, effect/pre-record, pre-advance, webhook, undo) matched the real
code closely enough to keep, once confirmed against each module directly rather than assumed:

1. **(a) claimed-not-yet-effected.** A worker claims a step (`claim_step`'s `FOR UPDATE SKIP
   LOCKED`) and writes its `step_attempts` row, but the node hasn't reached any `ctx.side_effect`
   call yet. Tested with `_test_sleep -> _test_effect`: the kill lands while `_test_sleep` is
   `running`, before the effect step even starts.
2. **(b) effected-not-yet-marked-done.** The side effect's real write (`record_test_effect`)
   already committed, but `side_effects.status` is still `'started'`, not `'done'` - exactly the
   crash window `SideEffectRunner.__call__`'s own docstring names, and the reason its `reconcile`
   parameter exists. Tested with the new `delay_after_effect_seconds` field.
3. **(c) step-succeeded-run-not-drained.** One step of a multi-step run is fully materialized
   (`succeeded`, its side effect `done`) while a sibling/downstream step is still pending - a crash
   between one step's own durability boundary and the run as a whole reaching a terminal state.
   Tested with `_test_effect(fp1) -> _test_sleep -> _test_effect(fp2)`.
4. **(d) webhook-mid-delivery.** A worker has claimed a `tool_webhook_deliveries` row
   (`status='delivering'`) and is mid-HTTP-call when it dies, before `deliver_one` can record the
   outcome. Tested by seeding a delivery row directly (bypassing the MCP tool-call path, same
   direct-seed style `test_chaos.py` itself uses for runs/steps) pointing at a local, deliberately
   slow-responding test HTTP receiver.
5. **(e) undo-mid-batch.** `apply_undo` dies between two of its own per-entry commits - its own
   code comment already names this gap (the customer-row commit and the `undo_log.undo_status`
   commit are not atomic with each other). Tested by seeding `undo_log` entries against a demo
   table living in the same throwaway Postgres container, running `apply_undo` in a killable
   subprocess (undo is API-triggered, not worker-queued - see `apps/api/routes/undo.py` - so there
   is no `apps.worker.main` process to kill for this one).

No paper citations beyond what the primer already verified (Sagas 1987, Helland 2007, Temporal's
durability docs, Jepsen's methodology, webhook delivery practice) - this workstream's job was
building the eval, not new literature.

## 3. Results
**None exist yet.** This file has never run. What was actually verified on this host:
- `uv run ruff check tests/chaos/test_fault_injection_matrix.py core/blocks/testing.py` - clean.
- `uv run mypy tests/chaos/test_fault_injection_matrix.py core/blocks/testing.py` - clean
  (`mypy --strict` project config).
- `uv run pytest tests/chaos/test_fault_injection_matrix.py --collect-only -v` - collects all 5
  tests, no errors.
- Running it (not collecting) was not attempted: it would `pytest.mark.skipif`-skip immediately on
  this Windows host, exactly like `test_chaos.py` already does, so there is nothing further to
  observe here.

**What would need to happen for real results to exist:** a Linux host (CI runner or a Linux dev
machine) with Docker available, running
`pytest tests/chaos/test_fault_injection_matrix.py -v` (each boundary test takes roughly: (a)-(c)
a few seconds each x `FAULT_MATRIX_RUN_COUNT` runs (default 5); (d) up to ~100s per run, dominated
by the webhook delivery queue's real, hardcoded 60s lease plus the worker's 30s reap poll; (e) a
few seconds). No `EVAL_BUDGET_USD` or LLM cost applies - this workstream makes zero LLM calls.

**Timing-precision honesty** (named directly, not hidden, per the primer's own instruction):
boundaries (a)-(d) are targeted by polling real engine/queue state every 50ms and killing as soon
as the target condition is observed true, with (b)/(c)/(d) each widening their own true window
with a deliberate delay so a 50ms poll reliably lands inside it - more precise than `test_chaos.py`'s
blind random-interval kill, but still with up to one poll interval of slop, and each test records
whether the kill actually landed inside the window (`hit`/`miss` counts for (a)-(c), a `landed`
boolean for (d)/(e)) rather than assuming it did. Boundary (e) has no equivalent state signal to
poll (`apply_undo` exposes no "mid-batch" marker), so it falls back to a fixed short sleep after
starting the subprocess - a genuine timing guess, not a targeted hit, exactly like the limitation
this task asked to be named rather than hidden.

**Overhead measurement (primer item 4):** not produced. There is no clean way to measure the
safety features' (idempotency checks, undo pre-image capture) overhead without either running the
matrix for real (which this host cannot do) or instrumenting a bypass into production code paths,
which `CLAUDE.md`'s hard rules on gateway isolation and "no TODO without a spec" would flag as
scope creep for this task. This is named here rather than hacked around.

## 4. "Explain it in 2 minutes"
The engine already has one chaos test that kills a random worker at a random moment and checks
nothing broke. That's a good smoke test, but it only exercises whatever boundary happens to get
hit by chance. This workstream builds five more targeted tests, each aimed at one specific
place in the code where a crash could theoretically lose a run, duplicate a side effect, or leave
an undo half-done - informed by reading the actual claim/effect/webhook/undo code, not guessed.
Each test polls the real database state and kills the worker (or the undo subprocess) right when
it's sitting in that exact window, then checks the system recovered correctly. None of this has
actually run yet, because the signal that makes it possible (`SIGKILL`, process groups) only
works on Linux, and this was written on Windows - so what exists today is a well-aimed, type-checked
test file waiting for a Linux machine to pull the trigger.

## 5. Five likely reviewer questions, with model answers
1. **"Why trust that your boundary conditions actually match the real crash windows, if you never
   ran it?"** Each condition was derived by reading the exact function (`execute_claimed_step`,
   `SideEffectRunner.__call__`, `claim_delivery`/`deliver_one`, `apply_undo`) and finding the real
   commit boundaries in the code, not by guessing from the primer's candidate list alone - the
   primer's own candidates were confirmed or adjusted against the actual implementation (noted in
   section 2 above). Static confidence, not dynamic proof.
2. **"Why single-worker instead of `test_chaos.py`'s pool of 4?"** Precision over concurrency: with
   one worker, "kill the process holding this step" is unambiguous, which is what boundary-targeted
   polling needs. `test_chaos.py` already covers multi-worker contention; this file's job is
   landing on a specific boundary, which a pool of indistinguishable workers makes harder, not
   easier.
3. **"Why does boundary (d) take ~100 seconds per run?"** The webhook delivery queue's lease
   (`_LEASE_SECONDS = 60` in `core/channels/mcp/webhooks.py`) and its worker's reap poll interval
   (`WEBHOOK_REAP_INTERVAL_SECONDS = 30` in `apps/worker/main.py`) are both hardcoded production
   constants, unlike the step lease which is settings-driven. Shortening them for the test would
   mean changing production delivery timing for every caller, which is out of this task's scope;
   the test accepts the real wait instead.
4. **"Isn't adding `delay_after_effect_seconds` to `_test_effect` itself a production code change
   you weren't supposed to make?"** It's additive, optional (default `0.0`, so every existing
   caller/test is unaffected), gated by the same `_test_only()` that every field on this node
   already requires, and it touches only the test-only node's own sleep timing - not
   `core/engine/sideeffects.py`'s actual idempotency logic, which is what the task's hard
   constraint protects.
5. **"What's the actual engineering risk if this matrix, once run on Linux, finds a real gap?"**
   Exactly the one the primer already named as plausible: a crash mid-`apply_undo` can leave a
   correctly-restored row recorded as `'conflict'` rather than `'undone'` (the module's own code
   comment already documents this as a known limitation, not something this task discovered). The
   test checks the *actual* row state, not just `undo_status`, specifically because of this.

## 6. Three quiz questions for the owner
1. Why can boundary (e) not reuse the same "poll real state, kill when true" technique that (a)-(d)
   use?
2. What would have to be true of `core/channels/mcp/webhooks.py` for boundary (d)'s test to run in
   under 10 seconds instead of ~100?
3. If this matrix runs on Linux and boundary (b) ever shows a duplicate `test_effects` row, what
   part of `core/engine/sideeffects.py` would that implicate, and why?

## 7. "I can't yet explain" checklist
- [ ] What this matrix would actually report on a real Linux run - the entire point of section 3's
      "none exist yet" is that this is genuinely unknown, not just unrehearsed.
- [ ] Whether `FAULT_MATRIX_RUN_COUNT=5` (the default) is enough to have confidence in the
      `hit`/`miss` polling ratio for boundaries (a)-(c), or whether a larger N would be needed once
      this runs for real.

## 8. The real run (2026-12-10)

### How it ran without a dedicated Linux machine
Docker Desktop's own backend is a Linux VM, so a throwaway Linux container with the host's Docker
socket bind-mounted in (`-v /var/run/docker.sock:/var/run/docker.sock`) can itself launch sibling
containers via `testcontainers`, without needing a separate CI runner or a real Linux box:
`docker run -d --name ws8-runner -v /var/run/docker.sock:/var/run/docker.sock -v
<repo>:/app python:3.12-slim sleep 3600`, then `uv sync --group dev` inside it (with
`UV_PROJECT_ENVIRONMENT` pointed outside the bind-mounted `/app` so the Linux venv never collides
with the host's own Windows `.venv`). Two Docker-Desktop-specific environment variables were
needed beyond that: `TESTCONTAINERS_RYUK_DISABLED=true` (the auto-cleanup "Reaper" container
can't be reached from inside a sibling container over this setup's networking) and
`TC_HOST=host.docker.internal` (testcontainers' computed container host otherwise doesn't resolve
from inside a container to where the sibling containers' published ports actually land on Docker
Desktop for Windows). Neither changes what's being tested - both are purely how the test discovers
its own dependencies.

### The real results: 5/5 pass, after five fixes
Running the full file immediately surfaced failures - 1/5 passed on the first attempt, the rest
failed for four different reasons. Each was investigated individually (isolated single-test runs,
and for boundary (b)/(e) a standalone diagnostic script querying `step_attempts.error` directly)
before concluding anything, specifically to avoid mistaking a harness bug for a production one or
vice versa:

1. **Real production bug, fixed:** `core/undo/service.py`'s `_undo_update`/`_undo_insert` compared
   the live row against `entry.after` via `to_jsonb(t) = %(after)s::jsonb` - raw JSONB equality.
   `make_row_json_safe` (SPEC-005 R7) stringifies a `Decimal` before it ever reaches `entry.after`
   (so a numeric column's after-image is the JSON *string* `"200.00"`), while Postgres's own
   `to_jsonb(t)` renders that same column as the bare JSON *number* `200.00` - never equal under
   JSONB equality. **This meant undo's compare-and-set could never match any row with a
   numeric/date/UUID column - every restore attempt silently reported a false `'conflict'` and
   never actually touched the row, even when nothing had actually conflicted.** Confirmed with a
   direct repro (20 accounts, numeric `balance` column, two `apply_undo` calls, zero actually
   restored, zero exceptions raised - it failed silently exactly as the code intended for a *real*
   conflict, which this wasn't). Fixed: both functions now decode `entry.after` via
   `jsonb_populate_record` (type-aware casting, already used for `entry.before`'s `SET` clause)
   and compare column-by-column with `IS NOT DISTINCT FROM` (NULL-safe - plain `t = a` row
   comparison would have traded the Decimal bug for a new one, since standard SQL row equality
   treats two NULLs as non-matching). Re-verified live after the fix: boundary (e) passes.
2. **Test-harness bug (not production), fixed:** `_test_effect` (`core/blocks/testing.py`), the
   synthetic node boundary (b) uses, called `ctx.side_effect(..., reconcile=None)` - no reconciler
   at all, unlike every real side-effecting node (`db_write`, `notify`, `mcp_write`, all three
   confirmed to pass a real `reconcile=` callback). With `reconcile=None`,
   `SideEffectRunner.__call__` *always* raises `SideEffectUnknown` on restart after a crash
   mid-effect (`core/engine/sideeffects.py` - working exactly as designed: fail closed when
   recovery can't be determined). So boundary (b) was really testing "a node with no reconciler
   always fails after this crash," not "does the engine's reconciliation path work" - the two
   are different questions, and only the second is what WS8 means to measure. Fixed by giving
   `TestEffectBlock` a real reconciler (added `test_effect_exists()` to
   `core/engine/testing_tables.py`, mirroring `db_write`'s own "check the target row's state"
   pattern) so it now exercises the same recovery path the real nodes do.
3. **Test-harness bug (not production), fixed:** boundary (e)'s subprocess script imported only
   `core.undo.service`, never `core.engine.models` - so `undo_log`'s foreign key to `steps.id`
   had no `steps` table registered in that process's SQLAlchemy metadata, and failed with
   `NoReferencedTableError` before `apply_undo` ever got to run. In production, `apply_undo` only
   ever runs inside the full application, which always has `core.engine.models` imported already
   - this gap existed only in the test's minimal subprocess script. Fixed with an explicit import.
4. **Test-harness bug (not production), fixed:** boundary (e)'s `connections` row used a literal
   placeholder `host="unused"` - but `apply_undo`'s connector genuinely tries to connect back to
   it, and `core.common.netguard.resolve_and_validate_host` correctly rejected the unresolvable
   hostname (working as designed: SSRF protection). Fixed by using the real testcontainers
   Postgres host/port (`engine.url.host`/`engine.url.port`) instead of a placeholder.
5. **Test-harness bugs (not production), fixed, three instances of the same root cause:**
   `get_secrets_store()` is `@lru_cache`d process-wide and was never cleared alongside
   `get_settings.cache_clear()`, so a test that wrote a secret via a freshly-pointed store could
   still be reading a *stale* cached store from an earlier test in the same pytest session
   (confirmed: running boundary (e) alone raised a different, unrelated error than running it
   after (d) in the same session - exactly what cache staleness predicts). Separately,
   `_worker_env()` built every spawned worker's environment as `dict(os.environ); env.update(
   DEFAULT_ENV)` - `DEFAULT_ENV`'s own generic `SECRETS_FILE` always clobbered a test's
   `monkeypatch.setenv` override for that same key, so a worker subprocess could never find a
   secret the test process itself had just written (boundary (d)'s webhook signing secret).
   Fixed: `get_secrets_store.cache_clear()` added alongside `get_settings.cache_clear()` in both
   (d) and (e); `_worker_env()` now re-applies `SECRETS_FILE`/`SECRETS_MASTER_KEY` from the
   ambient environment after the `DEFAULT_ENV` merge, so a caller's own override wins.
6. **A fifth, separate test-harness bug, not a timing flaw:** boundary (c)'s `condition_params`
   built its polling fingerprint as `f"boundary_c_1_{run_id}"`, but `make_definition(i)` built the
   actual planted fingerprint as `f"boundary_c_1_{i}"` (the loop index, not the run id) - the
   condition could *never* match, so every kill reported a "miss" (5/5, consistently, not a flaky
   timing issue as it first appeared). Fixed by threading the loop index `i` through
   `_run_boundary_matrix`'s `condition_params` callback alongside `run_id`.

After all five fixes, the full file passes end to end, both as isolated single-test runs and as
one combined `pytest tests/chaos/test_fault_injection_matrix.py` session (the combined run matters
specifically because fix 5 above was a cross-test contamination bug that only shows up when tests
share a process): `5 passed in 333.59s`.

### Honest framing of what this does and doesn't establish
Four of the five bugs found were in the test harness, not the engine - which is a real, useful
result in its own right (the matrix needed debugging before it could measure anything), but it
means most of this run's effort went into making the measurement trustworthy, not into the
measurement itself. The one finding that *is* about the engine - the undo compare-and-set bug - is
real, reproduced directly, and now fixed and re-verified; it is the one number from this run that
belongs in the final report as a genuine WS8 result. The "5/5 boundaries pass" headline is true
but should not be read as "WS8 proves the engine is fully durable" - it proves these five specific,
narrowly-targeted crash windows recover correctly *now*, on this one planted scenario per boundary,
at `FAULT_MATRIX_RUN_COUNT=5` runs each for (a)-(c). It does not generalize beyond what was
planted, and overhead measurement (primer item 4) still wasn't produced (same reason as before:
no clean way to measure it without instrumenting a bypass, which was out of scope here too).

## Status
**Matrix built and executed for real (2026-12-10).** All 5 boundaries pass. One real production
bug found and fixed (`core/undo/service.py`'s compare-and-set, section 8.1) - this is WS8's
substantive result. Four additional bugs found and fixed were in the test harness itself, not
production code (section 8, items 2-6) - necessary to make the measurement trustworthy, not
findings about the engine. Not measured: safety-feature overhead (primer item 4, still open) and
anything beyond the five specific planted scenarios (no generalization claim made).
