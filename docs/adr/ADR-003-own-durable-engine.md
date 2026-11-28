---
status: approved
owner: core/engine
last_reviewed: 2026-11-28
purpose: Record the decision to build our own durable execution engine on Postgres.
---
# ADR-003: Build our own durable engine on Postgres

**Status:** accepted, with a revisit rule · **Date:** 2026-11-28

## Context
Durable execution libraries exist (for example DBOS, Temporal). Datapilot's engine must also integrate
approvals that wait for days, the policy engine, the undo log and per-step cost tracking, and the
engine is a central part of what this project demonstrates.

## Decision
Build a small durable engine on Postgres (runs, steps, queue, leases, retries, idempotent side
effects), borrowing proven patterns from those systems. It is block-agnostic and knows only the
`Block` interface.

## Consequences
Full control and deep integration; more to build and test (the chaos test is the safety net).
**Revisit rule:** if the engine (SPEC-007) takes more than two weeks longer than planned, evaluate
adopting an existing library behind the same `Block` interface.

## Alternatives considered
DBOS or Temporal: faster start, less control over approval, policy and undo integration.
