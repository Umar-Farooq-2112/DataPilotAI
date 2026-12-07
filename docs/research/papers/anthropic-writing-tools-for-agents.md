---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS7 - verified reference for Anthropic's own engineering guidance on agent tool design (not a peer-reviewed paper).
---
# Anthropic Engineering - "Writing Effective Tools for Agents"

**Citation:** Anthropic engineering blog, anthropic.com/engineering/writing-tools-for-agents (also
mirrored at anthropic.com/research/writing-tools-for-agents). Not a peer-reviewed paper - first-
party engineering guidance, cited as such per `RESEARCH_PLAN.md`'s own description ("Anthropic
engineering guidance on writing tools for agents").

**Verification:** `VERIFIED` as a live, official Anthropic-owned page (anthropic.com/engineering/...).

**Content summary:** Recommends designing tools specifically for agent consumption rather than
porting human-facing API conventions directly: pick a small, well-namespaced set of tools rather
than exposing every possible operation; return meaningful, token-efficient context from each tool
call; iterate tool descriptions/specs empirically against real agent evaluations, not just
intuition.

**Applies to Datapilot because:** WS7's template set (`entity_list`, `entity_lookup`,
`entity_search`, `status_update`, `anomaly_watch`) is already a small, curated, purpose-built set
rather than one generic "run arbitrary SQL" tool - this guidance is direct first-party support for
that existing design choice, and its "iterate against real evaluations" principle is exactly what
WS7's own ablation (schema-only vs. map-enriched vs. rule-constrained) is structured to do.
