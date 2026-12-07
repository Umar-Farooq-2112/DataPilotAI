---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS6 - verified citation for structural (non-prompt) agent-security design patterns.
---
# Beurer-Kellner et al. - "Design Patterns for Securing LLM Agents against Prompt Injections"

**Citation:** Luca Beurer-Kellner et al. (ETH Zurich, IBM, Google, and others), 2025.
arXiv:2506.08837.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2506.08837) and independent coverage
(Simon Willison's weblog, simonwillison.net/2025/Jun/13/prompt-injection-design-patterns/).

**Method summary:** Proposes six structural design patterns for agents - not prompt wording - that
give provable resistance to prompt injection by *constraining what the agent can do*, each a
different utility/security tradeoff. Examples: the Action-Selector pattern (the agent only picks
from a fixed menu of actions and never sees its own action's output fed back in, so it cannot be
redirected mid-task); the Dual LLM pattern (a privileged LLM orchestrates a quarantined LLM that
only ever returns symbolic references to untrusted content, never the raw content itself).
Validated across ten real agent case studies.

**What it claims/shows:** The strongest defenses against prompt injection are architectural
(what the agent is structurally capable of doing), not linguistic (how the prompt is worded) -
directly reinforces `CLAUDE.md`'s own "guardrails are code, not prompts" hard rule, independently of
Datapilot's own design.

**Applies to Datapilot because:** `core/analyzer`'s meanings/rules nodes already follow a pattern
close to "Context-Minimization" (the LLM only ever sees stats/samples, never issues its own SQL or
takes its own actions) and WS7's template-based tool generation (fixed parameterized SQL templates,
no free-form agent SQL) is structurally similar to the Action-Selector pattern - this paper is the
citable source for *why* those existing structural choices are the right shape, and a checklist
against which WS6's "which structural defenses hold up" question can be scored.
