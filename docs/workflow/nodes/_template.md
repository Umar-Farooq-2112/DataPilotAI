---
status: draft
owner: core/blocks
last_reviewed: 2026-11-28
purpose: Template for one node doc; copy to <node>.md.
---
# `<node type>` (version N)

**Purpose:** one sentence
**Category:** trigger | data | ai | flow | human | output
**Side effects:** none | reads database | writes database | sends notification
**Policy hooks:** which policy rules run before it (for example write approval)

## Config
| Field | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |

Example config (JSON).

## Inputs
What it reads from earlier nodes, as `node_id.field` paths, with types.

## Outputs
Fields it produces for later nodes, with types and an example.

## Behavior
Step by step: what it does, how limits apply, what is checkpointed, how it stays idempotent.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |

## Cost
Whether it calls a model (which tier) and the expected token use.

## Example
A minimal workflow snippet that uses it.
