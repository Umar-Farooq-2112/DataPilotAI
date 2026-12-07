---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS8 - verified citation for Helland's "entities and activities" scalability argument against distributed transactions.
---
# Helland - "Life Beyond Distributed Transactions: An Apostate's Opinion"

**Citation:** Pat Helland. CIDR 2007.

**Verification:** `VERIFIED` via the original CIDR 2007 PDF (ics.uci.edu/~cs223/papers/cidr07p15)
and an independent paper-summary blog (blog.acolyer.org/2014/11/20/life-beyond-distributed-transactions)
describing the same venue and thesis.

**Method summary:** Argues that distributed transactions (two-phase commit across many systems)
don't scale in practice - real large-scale systems split into an "entity" layer (data with
transactional semantics inside one scaling unit) and an "activity" layer (business processes that
span entities using asynchronous messages and idempotent, at-least-once delivery instead of a
cross-system transaction).

**What it claims/shows:** Real systems abandon cross-system ACID at scale not as a compromise but
as the correct architecture - idempotency and message-based coordination replace distributed
transactions, and this tradeoff is deliberate, not a corner cut.

**Applies to Datapilot because:** it's the architectural justification for the engine's own design
(durable runs made of steps communicating via the job queue, each with an idempotency key, rather
than one cross-system transaction spanning the whole run) and specifically for the webhook/outbox
side-effect model WS8 reads about next - a citable reason "every external effect has an idempotency
key" (`CLAUDE.md`'s own hard rule) is the correct architecture for this problem shape, not merely a
safety net.
