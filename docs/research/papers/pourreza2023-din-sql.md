---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS7 - verified citation for DIN-SQL, decomposed in-context text-to-SQL with self-correction.
---
# Pourreza, Rafiei - "DIN-SQL: Decomposed In-Context Learning of Text-to-SQL with Self-Correction"

**Citation:** Mohammadreza Pourreza, Davood Rafiei. NeurIPS 2023. arXiv:2304.11015.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2304.11015), the NeurIPS 2023 poster page
(neurips.cc/virtual/2023/poster/70430), and the official proceedings PDF
(papers.neurips.cc/paper_files/paper/2023/file/72223cc66f63ca1aa59edaec1b3670e6-Paper-Conference.pdf).

**Method summary:** Decomposes text-to-SQL generation into sub-tasks (schema linking, query
classification by difficulty, SQL generation, self-correction) each handled by its own targeted
prompt, rather than one single end-to-end generation call - reached new state of the art on Spider
(85.3% execution accuracy) and BIRD (55.9%) at the time.

**What it claims/shows:** Decomposing a hard generation task into smaller, independently-prompted
sub-tasks improves both accuracy and (implicitly) reviewability of each step, compared to one
monolithic generation call.

**Applies to Datapilot because:** it's a second free-form-generation accuracy data point (alongside
DAIL-SQL) for the "why constrained templates beat free-form SQL" comparison, and its decomposition
idea (schema linking as its own sub-task) is directly relevant to WS7's tool-description-generation
question (using table/column meanings, WS3's subject, to improve which parameters a template-based
tool exposes) - a decomposed, auditable pipeline rather than one LLM call doing everything at once.
