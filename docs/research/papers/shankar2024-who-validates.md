---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS3 - verified citation and applicability of LLM-as-judge validity risks.
---
# Shankar et al. - "Who Validates the Validators? Aligning LLM-Assisted Evaluation of LLM Outputs with Human Preferences"

**Citation:** Shreya Shankar, J.D. Zamfirescu-Pereira, Bjorn Hartmann, Aditya G. Parameswaran, Ian
Arawjo. "Who Validates the Validators? Aligning LLM-Assisted Evaluation of LLM Outputs with Human
Preferences." UIST '24, Pittsburgh, PA, 2024. arXiv:2404.12272.

**Verification:** `VERIFIED`. Confirmed via arXiv (arxiv.org/abs/2404.12272), a Berkeley EECS
faculty bibliography page, and the ACM UIST '24 program listing. Author list and venue consistent
across sources.

**Method summary:** Not a new LLM-judge technique - a critique and a mitigation. Shows LLM-
generated evaluators (prompts or code used to judge another LLM's output) inherit the same
failure modes as the LLM being judged, so using one LLM to "grade" another without human
validation just moves the trust problem, it doesn't solve it. Proposes EvalGen, a mixed-initiative
interface that helps a human align an LLM-judge's criteria with their own actual preferences,
rather than trusting the judge's own stated rubric.

**What it claims:** An LLM-as-judge score is only as trustworthy as its alignment with real human
judgments on the same items - that alignment must be checked, not assumed, and tends to need
iterative human-in-the-loop refinement of the judge's own criteria.

**What its evaluation shows:** User studies with EvalGen showing that mixed-initiative, human-
guided criteria refinement produces judges that track human preference better than fixed,
un-refined LLM-judge prompts.

**Limits:** HCI/tooling paper, not a benchmark with a single transferable accuracy number - its
contribution is the critique and the interaction pattern, not a reusable judge model.

**Applies to Datapilot because:** the plan explicitly allows "LLM-as-judge may supplement but must
be checked against those human labels" for WS3's meanings-quality eval - this paper is the direct
justification for that rule: never substitute an LLM judge's score for the owner's blind-labeled
sample without first checking the two agree, exactly the trap this paper documents.
