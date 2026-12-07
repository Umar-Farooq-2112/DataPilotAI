---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS8 - verified reference for Jepsen-style fault-injection testing (methodology, not a single paper).
---
# Kingsbury - Jepsen (fault-injection testing methodology)

**Citation:** Kyle Kingsbury ("aphyr"), Jepsen project and associated analyses; methodology
summarized in "Abstracting the Geniuses Away from Failure Testing," CACM 2018 (ACM Queue original:
queue.acm.org/detail.cfm?id=3155114). Cited per `RESEARCH_PLAN.md`'s own description ("fault-
injection testing in the Jepsen style") as a methodology/approach, not one fixed result.

**Verification:** `VERIFIED` via the CACM abstract page (cacm.acm.org/magazines/2018/1/223887-...)
and the official project repo (github.com/jepsen-io, mirrored at github.com/mkcp/jepsen).

**Method summary:** Black-box fault injection against real, unmodified distributed systems: run a
real workload, inject real faults (network partitions, process kills, clock skew) while it runs,
then check the resulting operation history for correctness violations (e.g. a claimed-linearizable
database that actually lost or duplicated a write under partition) - checking what a system actually
does under faults, not auditing its code for faults it is supposed to handle.

**What it claims/shows:** Many systems that claim strong consistency/durability guarantees violate
them under real, reproducible fault conditions, found by black-box testing rather than code review.

**Applies to Datapilot because:** it's the direct methodology for WS8's own "fault-injection matrix
(crash at each boundary x N runs)" eval - treat the engine as a black box, inject a crash at each
step boundary, and check the resulting run state (lost runs, duplicate side effects, undo fidelity)
against what durability was claimed, rather than assuming the durable-execution design (Sagas,
Helland, Temporal-style determinism) is sufficient just because it's the right shape on paper.
