---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS7 - verified citation for Gorilla, LLM API-calling accuracy and hallucination.
---
# Patil, Zhang, Wang, Gonzalez - "Gorilla: Large Language Model Connected with Massive APIs"

**Citation:** Shishir G. Patil, Tianjun Zhang, Xin Wang, Joseph E. Gonzalez. NeurIPS 2024
(initial preprint 2023). arXiv:2305.15334.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2305.15334), the official project site
(gorilla.cs.berkeley.edu), and the NeurIPS 2024 listing (nips.cc/virtual/2024/poster/93353).

**Method summary:** Fine-tunes (with retrieval augmentation) a model specifically to select the
correct API call, with correct syntax, from a large and overlapping set of real API
documentation (1,600+ APIs scraped from model hubs) - built alongside APIBench, a benchmark of
API-calling accuracy and hallucination rate.

**What it claims/shows:** Fine-tuning plus retrieval substantially reduces hallucinated/invalid API
calls compared to prompting a general-purpose model alone, even with a very large and overlapping
tool set.

**Applies to Datapilot because:** it's a directly relevant data point for WS7's "does the knowledge
map add to tool quality" question - Gorilla's retrieval-augmented approach is one answer to "how
does a model pick the right tool/API out of many," and its APIBench hallucination metric is a
template for how WS7 might measure invalid-parameter/invalid-tool-call rate in its own ablation
(schema-only vs. map-enriched vs. rule-constrained).
