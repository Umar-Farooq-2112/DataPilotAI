---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS3 - verified citation for ChatGPT-based column type annotation.
---
# Korini, Bizer - "Column Type Annotation using ChatGPT"

**Citation:** Keti Korini, Christian Bizer. "Column Type Annotation using ChatGPT." VLDB 2023
Tabular Data Analysis (TaDa) Workshop - best paper award. arXiv:2306.00745.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2306.00745), dblp
(dblp.uni-trier.de/rec/conf/vldb/KoriniB23.html), and the University of Mannheim's publication
record (madoc.bib.uni-mannheim.de/65132/).

**Method summary:** Evaluates zero-/few-shot prompt designs for column type annotation with
ChatGPT, including a two-step pipeline (narrow the candidate type set first, then classify) to
handle large semantic-type vocabularies that don't fit well in one prompt.

**What it claims/shows:** An LLM can deliver competitive column-typing results with little or no
task-specific training data, but prompt design (especially how the type vocabulary is presented)
materially affects accuracy - not a drop-in, any-prompt-works result.

**Applies to Datapilot because:** `core/analyzer/meanings.py`'s `semantic_type`/`pii` fields are
exactly this task, done today as part of one combined meanings call rather than as its own
focused sub-task - this paper is direct evidence for the "payload ablation" and "prompt v2"
candidates in WS3, specifically around how the type/PII portion of the prompt is structured.
