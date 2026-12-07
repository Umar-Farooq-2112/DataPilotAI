---
status: unverified
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - explicit UNVERIFIED record for CHAT2RULES, per RESEARCH_PLAN.md's own instruction to search and flag if no academic paper exists.
---
# CHAT2RULES - no academic paper found

**Status:** `UNVERIFIED`. Per `RESEARCH_PLAN.md`'s own WS4 entry: "Recent LLM-based rule generation
(e.g. CHAT2RULES) was seen only in patent text: search for the academic paper and mark UNVERIFIED
if none is found." That search was run; none was found.

**What was found instead:** Two US patents under the CHAT2DATA/CHAT2RULES name -
"Database constraint and rule learning using large language models" (US12475086B2) and "Automatic
database enrichment and curation using large language models" (US12242433) - both on Google
Patents, describing CHAT2RULES as a component that presents an LLM with a "Relation Understanding"
summary of a table and asks it to generate error-detection rules. No peer-reviewed paper, workshop
paper, or arXiv preprint under this name was found in this search.

**Adjacent, independently verified work found in the same search:** "Data Quality Rule Generation
with LLMs" (arXiv:2609.06053, Glock et al.) and a 2025 TU Wien thesis, "Template-Guided Rule
Generation and Evaluation for Data Quality Using Large Language Models" (Schneider,
repositum.tuwien.at/handle/20.500.12708/221852) - both genuine academic sources on the same
general topic (LLM-generated data-quality rules), but neither is CHAT2RULES itself and neither is
cited by WS4 as a decision input; noted here only so a future search isn't repeated from scratch.

**Do not rely on this for WS4 decisions.** Per the project's research rules, an unverified source
must not be used to justify an ADR or spec requirement. If WS4 wants "LLM as rule-meaningfulness
classifier" (already in its own candidate-upgrades list, independent of CHAT2RULES), that question
should be evaluated directly against Datapilot's own miners' output, not justified by citing this
patent-only system.
