---
status: draft
owner: specs
last_reviewed: 2026-11-28
purpose: Template for feature specs; copy to SPEC-0NN-<name>.md.
---
# SPEC-0NN: <title>

**Status:** draft | approved | implemented
**Depends on:** SPEC-0xx, ...
**Modules touched:** core/engine, apps/api, ...

## Goal
Why this exists, in one paragraph.

## Behavior
What the user or the system does, step by step, in plain words.

## Requirements
Numbered and testable: "The system must ..."

## Contracts
- **API:** endpoints added or changed (link to `docs/api/endpoints/...`)
- **Data:** tables, columns, migrations (update `docs/architecture/data-model.md`)
- **Interfaces, nodes, events:** signatures and schemas

## Acceptance criteria
Given / when / then. Each one becomes at least one automated test.

## Out of scope
What this spec deliberately does not do.

## Test plan
Unit, integration, chaos or eval tests; which sample databases and fixtures.

## Docs to update
The exact files in `docs/` that change with this spec.

## Open questions
Anything unresolved. A spec with open questions is not approved.
