---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS8 - verified reference for Temporal's durable-execution model (engineering docs, not a paper).
---
# Temporal - "What is Durable Execution?" / Determinism documentation

**Citation:** docs.temporal.io/durable-execution and docs.temporal.io/workflow-definition
(Temporal's own documentation). Not a peer-reviewed paper - durable-execution engineering
documentation, cited as such per `RESEARCH_PLAN.md`'s own description.

**Verification:** `VERIFIED` as live, official Temporal-owned documentation pages.

**Content summary:** A durable-execution system records every step of a workflow's progress
(an "event history": scheduled activities, their results, timers, received signals) so a crashed
worker can resume exactly where it left off by replaying that history - but this only works if the
workflow code itself is deterministic (same history in, same sequence of commands out); any
non-deterministic operation (the current time, a random value, an API/LLM/database call) must be
isolated in a separate "activity" the engine treats as an opaque, retried unit, never replayed
inline.

**What it claims/shows:** The determinism constraint is described as "the hardest part... and the
most common source of production failures for new users" - durable replay is not free; it demands
real discipline about where non-determinism is allowed to live.

**Applies to Datapilot because:** `core/engine`'s claim/execute-step model is the same shape (a
durable run resumes by re-claiming its next unclaimed step, not by replaying prior steps) - but
Temporal's specific determinism warning is a direct checklist for WS8's own question "at which step
boundaries can a crash cause a lost run or a duplicate side effect": any step that reads the clock,
calls an LLM, or queries a database needs the same opaque-activity treatment Temporal prescribes, a
concrete thing for the fault-injection matrix to actually test rather than assume is already handled.
