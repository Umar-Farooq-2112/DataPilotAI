---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: Plain-language primer on WS8 (safe execution: practice runs, approvals, undo, durability) before any WS8 code changes.
---
# WS8 primer: safe execution

## Why this workstream exists
`core/engine` already implements durable runs (claim/execute step model, see
`core/engine/scheduler.py`/`runner`), practice database copies, policy checks, chaos tests, and
audit/cost tracking. WS8 measures whether the durability and undo guarantees this architecture is
supposed to provide actually hold under real, injected faults - not whether the architecture is the
right shape (prior workstreams already established durable-execution-via-steps is the standard
pattern) but whether this specific implementation delivers on it.

## The three ideas you need

**1. Durability by steps, not by one long transaction, is the standard answer - but it has a
cost.** Sagas (Garcia-Molina and Salem 1987) show a long-running operation can be made atomic-
in-effect by splitting it into steps with compensations, instead of one long-held lock. Helland
(2007) argues real large-scale systems deliberately choose this (idempotent messages between
"entities," not cross-system transactions) because distributed transactions don't scale - this is
architecture, not a corner cut. `core/engine`'s run/step model already follows this shape.

**2. Durable replay only works if non-determinism is isolated.** Temporal's own documentation
calls this "the hardest part... and the most common source of production failures" - any step that
reads the clock, calls an LLM, or queries a database must be treated as an opaque unit the engine
retries, never silently replayed inline as if it were pure logic. This is the concrete thing WS8's
fault-injection matrix should check for every step kind in `core/engine`, not assume from the
step/claim model's existence.

**3. Testing durability claims means injecting real faults, not auditing the code for them.**
Jepsen's whole methodology (Kingsbury) is black-box: run a real workload, kill/partition/skew the
clock mid-run, then check whether the claimed guarantee (no lost runs, no duplicate side effects)
actually held in the resulting state - not whether the code looks like it should handle it. The
same discipline applies to webhook delivery specifically: the industry-standard practices
(at-least-once delivery, idempotency-key deduplication, HMAC signing, bounded retry/backoff) are
each independently checkable against a real crash-mid-delivery scenario, not just "we use a
transactional outbox" as a checkbox.

## What WS8 actually delivers
1. A fault-injection matrix: crash at each step boundary, N runs per boundary, checking for lost
   runs, duplicate side effects, and undo fidelity (does undo restore exact prior state for every
   write tool, not an approximation).
2. A verification that the idempotency-key discipline (`CLAUDE.md`'s hard rule: every external
   effect has one) actually prevents duplicate side effects when a crash forces a retry, for every
   external-effect kind the engine has (webhooks included).
3. A transactional-outbox implementation for webhooks, if the fault-injection matrix finds the
   current delivery path can lose a webhook on a crash between the side effect committing and the
   webhook being sent.
4. An overhead measurement: what the safety features (idempotency checks, outbox relay, undo
   pre-image capture) cost in latency/throughput, so the safety/cost tradeoff is reported, not
   assumed free.

## Common misconceptions
- "The engine already has chaos tests, so durability is already measured." Existing chaos tests
  check that the system *handles* certain faults; WS8's job is specifically the fault-injection
  *matrix* (every step boundary, not a sample) plus explicit invariants (lost runs, duplicate
  effects, undo fidelity) checked as a result, the Jepsen discipline of checking outcomes, not code.
- "An idempotency key means a retried step can never cause a duplicate effect." It means the
  *receiving* side can dedupe by that key - but only if every consumer (including a webhook
  endpoint) actually checks it. The matrix should verify this end to end, including the webhook
  receiver side's behavior, not just that the key is generated and attached.
- "Undo just needs to run the compensating action." A correct compensation must restore *exact*
  prior state, including when it's triggered after a crash and retry - WS8's "undo fidelity"
  invariant exists because "the compensation ran" and "the compensation fully restored state" are
  different claims.

## Scope note (before any implementation)
The fault-injection matrix (item 1) and the overhead measurement (item 4) both mean deliberately
crashing/killing real local processes mid-run against the dev databases - a different kind of risk
than LLM spend (no cost ledger impact) but still a real-infrastructure action with its own blast
radius (which processes, how many times, against which environment) worth confirming with the
owner before running at scale, consistent with how every destructive or spend-adjacent step in this
research track has been gated so far. This primer and the verified sources are intentionally as far
as WS8 went without the owner present to scope that.


**Decision (owner-delegated, 2026-12-08):** build the fault-injection matrix as a direct extension
of the existing `tests/chaos/test_chaos.py` pattern (SIGKILL a random worker process, real local
Docker Postgres+Redis via testcontainers, no customer data, no network exposure) - one test per step
boundary kind, N=5 runs each, checking the three named invariants (no lost runs, no duplicate side
effects, undo fidelity). Same blast radius as the existing chaos test (already accepted into this
repo), so no new category of risk. Note honestly, matching that existing test's own documented
precedent: `SIGKILL`/process-group semantics are POSIX-only, so this will be `pytest.mark.skipif` on
this Windows host exactly like `test_chaos.py` already is - verify it imports, typechecks, and
`pytest --collect-only`s cleanly, and say explicitly that it has not actually executed here.

**Update (2026-12-10):** executed for real, via a throwaway Linux container with the host's
Docker socket mounted in (no dedicated Linux machine needed) - see
`docs/research/handoff/WS8.md` section 8. Result: all 5 boundaries pass, after fixing one real
production bug (`core/undo/service.py`'s compare-and-set compared a `Decimal`-stringified JSON
value against Postgres's own native-typed `to_jsonb()`, so it could never match a numeric column
and silently never restored anything) and four bugs in the test harness itself (missing
reconciler on the test-only effect node, stale cached secrets store, a placeholder hostname, and a
fingerprint parameter mismatch) - each one found and fixed individually, not papered over.
