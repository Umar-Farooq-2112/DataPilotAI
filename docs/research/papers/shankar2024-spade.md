---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - verified citation for SPADE, synthesizing data-quality assertions for LLM pipeline outputs.
---
# Shankar et al. - "SPADE: Synthesizing Data Quality Assertions for Large Language Model Pipelines"

**Citation:** Shreya Shankar, Haotian Li, Parth Asawa, Madelon Hulsebos, Yiming Lin, J.D.
Zamfirescu-Pereira, Harrison Chase, William Fu-Hinthorn, Aditya Parameswaran, Eugene Wu. PVLDB
17(12), 2024 (VLDB 2024). arXiv:2401.03038.

**Verification:** `VERIFIED` via the official VLDB paper page (vldb.org/pvldb/volumes/17/paper/...)
and arXiv (arxiv.org/pdf/2401.03038).

**Method summary:** Analyzes the diffs between successive versions of an LLM prompt template
(each edit usually encodes a lesson learned about a failure mode) to automatically synthesize
candidate assertions that catch bad LLM outputs, then filters candidates against labeled
input/output examples to drop redundant or inaccurate ones while keeping failure coverage.

**What it claims/shows:** Across nine real production LLM pipelines, reduces assertion count by
14% and false failures by 21% versus simpler assertion-generation baselines; deployed in
LangSmith across 2000+ pipelines.

**Applies to Datapilot because:** this is the same authorship group as Shankar et al.'s "Who
validates the validators?" (already cited for WS3) applied one step further - here the "assertion"
being synthesized is itself about LLM *output* quality, directly relevant to WS4's "is the LLM
better as a filter (business-meaningful or accidental?) than as an explainer" question, since
SPADE's core move is deriving an automatic check from accumulated human judgment rather than
asking a second LLM call to judge the first one blind.
