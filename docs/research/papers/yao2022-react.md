---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS7 - verified citation for ReAct, interleaved reasoning and tool-acting.
---
# Yao et al. - "ReAct: Synergizing Reasoning and Acting in Language Models"

**Citation:** Shunyu Yao, Jeffrey Zhao, Dian Yu, Nan Du, Izhak Shafran, Karthik Narasimhan, Yuan
Cao. ICLR 2023. arXiv:2210.03629.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2210.03629) and the ICLR 2023 listing
(iclr.cc/virtual/2023/11003).

**Method summary:** Interleaves explicit reasoning traces ("thoughts") with tool-calling actions in
one prompting loop, so the model's reasoning can track and update its own plan as actions return
new information, rather than committing to a full plan before acting or acting without any visible
reasoning trace at all.

**What it claims/shows:** The combined reason+act pattern outperforms reasoning-only or
acting-only baselines, and produces more interpretable/trustworthy traces a human reviewer can
follow.

**Applies to Datapilot because:** it's the standard reference pattern for any agent harness that
calls generated tools in sequence - WS7's "tiny agent harness... used only as a measurement
instrument, not shipped as a feature" (the plan's own scope note) is almost certainly going to be
ReAct-shaped or a variant of it; naming the source here means that choice, when made, is a
deliberate reuse of a known pattern rather than an unexamined implementation detail.
