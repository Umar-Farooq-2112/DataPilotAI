---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS8 - verified citation for Sagas, the foundational long-running-transaction pattern.
---
# Garcia-Molina, Salem - "Sagas"

**Citation:** Hector Garcia-Molina, Kenneth Salem. SIGMOD 1987, pp. 249-259.

**Verification:** `VERIFIED` via the bibtex.github.io SIGMOD-1987 index and a corroborating summary
on an independent engineering blog (dev.to/temporalio/paper-summary-sagas-4bb6) describing the same
paper and venue.

**Method summary:** A saga is a long-lived transaction (LLT) expressed as a sequence of smaller
sub-transactions, each with a defined compensating transaction, such that the whole LLT is
observably atomic (it appears to have either fully happened or not happened at all) without ever
holding one long database lock across the whole sequence.

**What it claims/shows:** Breaking a long-running operation into steps with compensations gives
atomicity-like guarantees on existing database systems that don't natively support holding one
transaction open that long - foundational for any workflow engine running multi-step operations
against a database.

**Applies to Datapilot because:** it's the formal origin of the durable-execution pattern
`core/engine` already implements (durable runs made of discrete claimed/executed steps, not one
long transaction) and specifically the undo subsystem's "compensating action" design - this paper
is the citable reason undo-as-compensation (rather than literal transaction rollback across steps)
is the correct pattern, not a workaround.
