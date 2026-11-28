---
status: approved
owner: architecture
last_reviewed: 2026-11-28
purpose: Record the choice of PostgreSQL as the platform database and queue.
---
# ADR-002: PostgreSQL as the platform database and job queue

**Status:** accepted · **Date:** 2026-11-28

## Context
The platform stores workflows, runs, steps, approvals, undo logs and a cost ledger, and must claim
steps safely across workers. Saving a result, queuing the next step and recording a side effect must
succeed or fail together.

## Decision
PostgreSQL 16 holds all platform state and acts as the job queue using `FOR UPDATE SKIP LOCKED`.
JSONB stores workflow definitions and flexible payloads. Redis is used only for cache, rate limits and
short locks; object storage holds large step data.

## Consequences
Transactional consistency without a separate broker; one system to operate. If queue volume ever
exceeds what Postgres handles, a dedicated queue can replace `step_queue` behind the engine.

## Alternatives considered
MongoDB (weaker multi-document transactions, no equivalent queue primitive); Cassandra (eventual
consistency, built for scale we do not need); MySQL (weaker JSONB and queue support); RabbitMQ or
Kafka (extra infrastructure with no benefit in v1).
