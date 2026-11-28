---
status: approved
owner: architecture
last_reviewed: 2026-11-28
purpose: Record the decision to build a modular monolith rather than microservices.
---
# ADR-001: Modular monolith with process-level scaling

**Status:** accepted · **Date:** 2026-11-28

## Context
One developer, a short timeline, and a core feature (exactly-once execution with approvals and undo)
that depends on shared transactions between the engine, policy and undo log.

## Decision
One Python codebase with strict module boundaries, started as three processes (`api`, `worker`, `mcp`)
that share the core modules. Boundaries are enforced with import-linter; each module owns its tables.

## Consequences
Simple local development and deployment; transactions span modules where needed; no service
discovery or distributed tracing complexity. Any module (first candidates: LLM gateway, DB gateway,
channels) can be extracted into a service later because it is only called through its interface.

## Alternatives considered
Microservices from day one: more moving parts and distributed consistency problems with no benefit at
this scale.
