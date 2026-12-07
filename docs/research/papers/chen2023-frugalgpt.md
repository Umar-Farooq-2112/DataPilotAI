---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS6 - verified citation for FrugalGPT, LLM cascading for cost reduction.
---
# Chen, Zaharia, Zou - "FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving Performance"

**Citation:** Lingjiao Chen, Matei Zaharia, James Zou (Stanford), 2023. arXiv:2305.05176.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2305.05176), the ICML 2023 workshop listing
(icml.cc/virtual/2023/28267), and NSF PAR (par.nsf.gov/servlets/purl/10582326).

**Method summary:** Compares three cost-reduction strategies for LLM usage (prompt adaptation,
model approximation/distillation, and LLM cascading) and proposes FrugalGPT: call cheap models
first, use a separate scoring step to judge whether the cheap answer is "good enough," and escalate
to a more expensive model only when it isn't.

**What it claims/shows:** Can match GPT-4-level accuracy at up to 98% lower cost, or beat GPT-4's
accuracy at equal cost, by learning which query/model-cascade combinations work.

**Applies to Datapilot because:** `core/llm_gateway`'s routing today is `model_routes`-based but
static (one tier configured per analyzer call, decided ahead of time, not escalated per-query) -
this is the clearest precedent for WS6's "only one tier configured" limitation and the specific
technique (cascade with an escalation judge) a future tiering upgrade would implement, directly
relevant to the already-approved WS0 `fake`/tier-routing design this session built the provider
guard around.
