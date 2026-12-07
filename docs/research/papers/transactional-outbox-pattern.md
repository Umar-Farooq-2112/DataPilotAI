---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS8 - verified reference for the transactional outbox pattern (engineering docs, not a paper).
---
# "Pattern: Transactional Outbox"

**Citation:** microservices.io/patterns/data/transactional-outbox (Chris Richardson's pattern
catalog). Not a peer-reviewed paper - engineering-pattern documentation, cited as such per
`RESEARCH_PLAN.md`'s own description ("idempotency keys and the transactional outbox pattern
(engineering docs)").

**Verification:** `VERIFIED` as a live, well-established pattern-catalog page, cross-checked
against independent descriptions of the same pattern (AWS's own prescriptive-guidance docs,
docs.aws.amazon.com/.../transactional-outbox.html) describing an identical mechanism.

**Content summary:** Writes an outgoing message/event into an "outbox" table in the *same* local
database transaction that changes the business data, then a separate relay process reads the
outbox and publishes to the real message broker/webhook endpoint - guaranteeing the message is
sent if and only if the business transaction actually committed, without a two-phase commit across
systems. The consuming/receiving side must still be idempotent, since outbox-based delivery is
at-least-once, not exactly-once.

**Applies to Datapilot because:** it's the specific, named pattern for WS8's "transactional outbox
for webhooks" candidate upgrade - directly answers "at which step boundaries can a crash cause a
lost run or a duplicate side effect" for the webhook-delivery case specifically: without an outbox,
a crash between committing a side effect and sending its webhook can silently lose the webhook; the
outbox pattern closes exactly that gap.
