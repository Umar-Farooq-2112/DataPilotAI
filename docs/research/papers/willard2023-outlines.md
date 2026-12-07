---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS6 - verified citation for Outlines, grammar-constrained decoding for structured LLM output.
---
# Willard, Louf - "Efficient Guided Generation for Large Language Models" (Outlines)

**Citation:** Brandon T. Willard, Remi Louf, 2023. arXiv:2307.09702.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2307.09702) and the Hugging Face papers page
(huggingface.co/papers/2307.09702).

**Method summary:** Builds an index over the model's vocabulary ahead of time so that, at each
generation step, only tokens consistent with a regular expression or context-free grammar (e.g. a
JSON schema) can be sampled - guaranteeing valid structured output by construction, with
negligible added latency, rather than generating free text and repairing/retrying on failure.

**What it claims/shows:** Grammar-constrained decoding is both fast (near-zero overhead vs.
unconstrained generation) and correct by construction (invalid output becomes structurally
unreachable, not just less likely).

**Applies to Datapilot because:** `core/llm_gateway/structured_output.py`'s existing "structured-
output repair" step implies today's approach is generate-then-repair, not constrain-then-generate -
this paper is the direct alternative WS6 should compare it against (if the deployed models/providers
support constrained decoding, it could eliminate repair-step cost and the failure mode of an
unrepairable malformed response entirely, worth a measured comparison rather than assumed as better).
