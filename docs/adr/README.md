---
status: approved
owner: architecture
last_reviewed: 2026-11-28
purpose: Index of architecture decisions, accepted and still open.
---
# Architecture decision records

Format: see [_template.md](_template.md). One file per decision, numbered, never deleted (superseded
ones point to their replacement).

## Accepted
| ADR | Decision |
| --- | --- |
| [001](ADR-001-modular-monolith.md) | Modular monolith with process-level scaling |
| [002](ADR-002-postgres-platform-db.md) | PostgreSQL as the platform database and job queue |
| [003](ADR-003-own-durable-engine.md) | Build our own durable engine on Postgres |
| [005](ADR-005-async-everywhere.md) | All interfaces are async |
| [006](ADR-006-llm-gateway-tiers.md) | One LLM gateway; code asks for tiers, never models |
| [012](ADR-012-text-check-and-updated-at-trigger.md) | `text` + `CHECK` over enum types; a shared `updated_at` trigger |

## Open (decide in the spec noted)
| ADR | Question | Decided in |
| --- | --- | --- |
| 004 | Expression language for `condition` and parameter paths: small custom safe grammar vs JSONPath + CEL | SPEC-006 |
| 007 | Practice copy strategy for databases where we cannot `CREATE DATABASE` | SPEC-012 |
| 008 | Undo when rows changed after the agent's write: skip and report (default) vs offer forced undo | SPEC-009 |
| 009 | Approval timeouts and what happens at expiry | SPEC-009 |
| 010 | Where Jev probabilities are used in policy and at what thresholds (v2) | v2 |
| 011 | Exactly-once mechanism for customer-database writes (marker row vs lookup-before-commit) | SPEC-009 |
