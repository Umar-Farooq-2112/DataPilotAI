---
status: approved
owner: architecture
last_reviewed: 2026-11-28
purpose: Record the decision that all interface methods are async.
---
# ADR-005: All interfaces are async

**Status:** accepted · **Date:** 2026-11-28

## Context
The platform is I/O-bound: databases, model APIs and HTTP calls. Model calls may later stream.

## Decision
Every method of the extension interfaces (`Connector`, `Block`, `Trigger`, `ModelProvider`,
`NotificationChannel`, `Channel`, `PolicyRule`) is `async`. Capability lookups that do no I/O
(`ModelProvider.capabilities`, `map_error`) are synchronous.

## Consequences
One concurrency model across the codebase; higher worker concurrency per process. Blocking calls in
async code are forbidden (lint rule); CPU-heavy work goes to a thread pool.

## Alternatives considered
Sync with threads: simpler to write, worse at concurrent I/O, and awkward for streaming later.
