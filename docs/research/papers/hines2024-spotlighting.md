---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS6 - verified citation for Spotlighting, a prompt-framing defense against indirect injection.
---
# Hines et al. - "Defending Against Indirect Prompt Injection Attacks With Spotlighting"

**Citation:** Keegan Hines, Gary Lopez, Matthew Hall, Federico Zarfati, Yonatan Zunger, et al.
Microsoft Research, 2024. arXiv:2403.14720.

**Verification:** `VERIFIED` via the official Microsoft Research publication page
(microsoft.com/en-us/research/?p=1124166) and arXiv (arxiv.org/abs/2403.14720).

**Method summary:** "Spotlighting" is a family of prompt-framing techniques (datamarking - wrapping
untrusted content with distinctive marker tokens - and encoding, e.g. base64-ing the untrusted
span) that help the model reliably tell "this span is untrusted data" from "this span is my
instructions," without any model retraining.

**What it claims/shows:** Reduced indirect-injection attack success rate from over 50% to under 2%
on GPT-family models in their experiments, with negligible loss of task performance from the
framing changes themselves.

**Applies to Datapilot because:** it's a concrete, measurable instance of "injection defense is
prompt framing only" (`RESEARCH_PLAN.md`'s own description of WS6's current state) - gives WS6 a
specific technique (datamarking untrusted DB-derived content before it enters a prompt) to compare
against whatever framing `core/llm_gateway`'s prompts use today, rather than treating "prompt
framing" as one undifferentiated approach.
