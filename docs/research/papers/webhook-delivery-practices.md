---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS8 - verified reference for at-least-once webhook delivery, idempotency and HMAC signing practice (industry docs, not a paper).
---
# Webhook delivery practice - at-least-once, idempotency keys, HMAC signing

**Citation:** Industry pattern documentation, not one paper - cited per `RESEARCH_PLAN.md`'s own
description ("webhook delivery practice... engineering docs"). Cross-checked across multiple
independent vendor guides: Svix's "Webhook Delivery Guarantees"
(svix.com/resources/webhook-university/reliability/webhook-delivery-guarantees), Hookdeck's
"Building a Reliable Service for Sending Webhooks" (hookdeck.com/blog/building-reliable-outbound-webhooks),
and Gravitee's reliability guide (gravitee.io/webhook-reliability.html) - all describing the same
three practices independently.

**Verification:** `VERIFIED` as live, consistent cross-vendor documentation (Stripe, GitHub,
Shopify, Twilio are all cited across these sources as using the same at-least-once model).

**Content summary:** At-least-once delivery is the de facto industry standard (not exactly-once -
retries mean the same event can be delivered more than once); receivers must deduplicate by a
stable event/delivery ID rather than assume single delivery; HMAC-SHA256 request signing
(verified in constant time) is the standard authenticity check; senders should use exponential
backoff retry over a bounded number of attempts and return quickly, processing asynchronously.

**Applies to Datapilot because:** this is the exact shape of the transactional-outbox webhook
upgrade WS8 is evaluating (`core/notifications`/`core/channels`' webhook delivery) - the specific,
checkable requirements (idempotent receiver-side processing keyed by delivery ID, HMAC signing, bounded
retry/backoff) are what WS8's fault-injection matrix should verify are actually implemented, not just
assumed from "we have a webhook delivery system."
