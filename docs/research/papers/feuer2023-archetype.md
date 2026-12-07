---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS3 - verified citation for ArcheType's zero-shot LLM column typing.
---
# Feuer, Liu, Hegde, Freire - "ArcheType: A Novel Framework for Open-Source Column Type Annotation using Large Language Models"

**Citation:** Benjamin Feuer, Yurong Liu, Chinmay Hegde, Juliana Freire. Proceedings of the VLDB
Endowment, 2024 (initial preprint 2023). arXiv:2310.18208.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2310.18208), NSF PAR
(par.nsf.gov/biblio/10540025), and the official code repo (github.com/penfever/ArcheType).

**Method summary:** A practical pipeline for zero-shot column type annotation with open-source
LLMs: how to sample context from a column, serialize it into a prompt, query the model, and remap
its free-text answer back onto a fixed label set - plus three new domain-specific benchmarks
released alongside the code.

**What it claims/shows:** Open-source LLMs, with the right context-sampling and label-remapping
pipeline (not just a naive prompt), reach new state-of-the-art zero-shot and fine-tuned column-
typing results.

**Applies to Datapilot because:** it's a second, independent, open-source-model data point
alongside Korini/Bizer's ChatGPT-specific result - useful if WS3 wants to compare semantic-type
accuracy across providers/tiers (the plan's "small" vs. "mid" tier question) rather than assume
one model's prompt-design lessons transfer to another.
