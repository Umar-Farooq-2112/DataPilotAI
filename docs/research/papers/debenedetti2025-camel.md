---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS6 - verified citation for CaMeL, a capability-based sandbox against prompt injection.
---
# Debenedetti et al. - "CaMeL: Defeating Prompt Injections by Design"

**Citation:** Edoardo Debenedetti et al. (Google DeepMind), 2025. arXiv:2503.18813.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2503.18813) and the official code release
(github.com/google-research/camel-prompt-injection).

**Method summary:** Extracts the control flow and data flow of a *trusted* user query up front
(before the agent touches any untrusted data), then runs the agent inside a capability-based
sandbox where untrusted retrieved content can never alter which code path runs or exfiltrate data
across an unauthorized flow - security comes from the surrounding system, not from making the
model itself more robust.

**What it claims/shows:** Solves 77% of AgentDojo benchmark tasks with *provable* security
guarantees, vs. 84% for an undefended system - a measured utility cost for a hard security
guarantee, not a free win.

**Applies to Datapilot because:** it's the most rigorous "guardrails are code, not prompts"
precedent available for WS6/WS7 together - Datapilot's own node model (nodes only ever get `ctx.db`/
`ctx.llm`/`ctx.side_effect`, never raw network or filesystem access, per `CLAUDE.md`'s hard rules)
is already a capability-style sandbox at the node level; CaMeL names the formal property (control
flow determined before untrusted data is read) that WS6 should check the gateway and tool-generation
paths actually have, not just assume from the architecture diagram.
