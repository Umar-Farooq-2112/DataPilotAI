---
status: approved
owner: architecture
last_reviewed: 2026-11-30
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
| [004](ADR-004-expression-language.md) | Small, hand-written, safe expression grammar instead of JSONPath + CEL |
| [005](ADR-005-async-everywhere.md) | All interfaces are async |
| [006](ADR-006-llm-gateway-tiers.md) | One LLM gateway; code asks for tiers, never models |
| [008](ADR-008-undo-conflicts.md) | Undo is compare-and-set, never forced; a conflicting row is skipped and reported (superseded by 022) |
| [022](ADR-022-remove-user-facing-undo.md) | User-facing undo is removed; `undo_log` stays as an internal write record |
| [009](ADR-009-approval-timeouts.md) | Approval timeouts: `db_write` always fails on expiry; `approval`'s `on_timeout` picks reject or expire |
| [007](ADR-007-practice-copy-strategy.md) | Practice copies live on a platform-controlled scratch server, never on the customer's own |
| [011](ADR-011-exactly-once-customer-writes.md) | Exactly-once customer writes via `pg_xact_status`, not a marker row in the customer database |
| [012](ADR-012-text-check-and-updated-at-trigger.md) | `text` + `CHECK` over enum types; a shared `updated_at` trigger |

## Open (decide in the spec noted)
| ADR | Question | Decided in |
| --- | --- | --- |
| 010 | Where Jev probabilities are used in policy and at what thresholds (v2) | v2 |
