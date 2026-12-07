---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS7 - verified reference for OWASP's LLM Top 10, specifically Excessive Agency (not an academic paper).
---
# OWASP Top 10 for LLM Applications - "Excessive Agency"

**Citation:** OWASP GenAI Security Project, genai.owasp.org/llmrisk/llm062025-excessive-agency
(2025 edition; ranked LLM06; moved to #3 in the 2026 draft edition). Not a peer-reviewed paper -
an industry standards/checklist reference, cited as such.

**Verification:** `VERIFIED` as a live, official OWASP-owned page (owasp.org/www-project-top-10-for-
large-language-model-applications/2_0_vulns/LLM06_ExcessiveAgency).

**Content summary:** Defines Excessive Agency as damaging actions an LLM-integrated application
performs in response to unexpected, ambiguous, or manipulated model output - root-caused to one or
more of excessive functionality (the agent can do more than the task needs), excessive permissions
(broader access than necessary), or excessive autonomy (acting without a human/gate in the loop).

**Applies to Datapilot because:** it's a direct checklist against Datapilot's own existing design:
template-based tools scope functionality (no arbitrary SQL), the per-call audit log and
confirm/edit/reject workflow bound autonomy, and PII-column exclusion plus parameterized SQL bound
permissions - WS7's own eval (invalid-write rate, invalid-parameter rejection) is effectively
measuring whether this checklist's three root causes are actually controlled in practice, not just
addressed by the architecture on paper.
