---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS3 - verified citation and applicability of Sherlock's semantic column-type detection.
---
# Hulsebos et al. - "Sherlock: A Deep Learning Approach to Semantic Data Type Detection"

**Citation:** Madelon Hulsebos, Kevin Hu, Michiel Bakker, Emanuel Zgraggen, Arvind Satyanarayan,
Tim Kraska, Cagatay Demiralp, Cesar Hidalgo. "Sherlock: A Deep Learning Approach to Semantic Data
Type Detection." KDD '19, Anchorage, AK, 2019.

**Verification:** `VERIFIED`. Confirmed via the MIT Sherlock project page (sherlock.media.mit.edu,
the 2019-Sherlock-KDD.pdf), MIT DSpace (dspace.mit.edu/handle/1721.1/132281), and arXiv
(arxiv.org/abs/1905.10688). Author list and venue consistent across sources.

**Method summary:** A multi-input deep neural network trained on ~687K real columns (from the
VizNet corpus), predicting one of 78 semantic types (matched against DBpedia) per column from
1,588 engineered features: value statistics, character distributions, word embeddings, and
paragraph vectors - not the column name alone.

**What it claims:** Semantic column typing (is this column an email, a currency amount, a
timestamp, a status code...) is learnable from value *content*, not just the header name, and
generalizes well across a large, diverse real-world column corpus.

**What its evaluation shows:** Support-weighted F1 of 0.89, beating ML baselines, dictionary/regex
rules, and even crowdsourced human-annotator consensus on the same task.

**Limits:** Single-column only (no cross-column/table context) - Sato (next note) adds that.

**Applies to Datapilot because:** `core/analyzer/meanings.py` currently asks the LLM to infer
`semantic_type` and `pii` per column from scratch every time, with no deterministic pre-pass - the
plan's WS3 candidate upgrade ("deterministic semantic-type pre-pass... so the LLM fills only
ambiguous items") is exactly Sherlock's problem statement; Sherlock is evidence this is a
learnable, not just heuristic, problem, though a full retrain is out of scope - a smaller rule/
pattern pre-pass (email, UUID, currency, timestamp shapes) is the cheaper analog worth comparing.
