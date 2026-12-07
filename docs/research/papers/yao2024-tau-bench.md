---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS7/WS8 - verified citation for tau-bench, tool-agent-user interaction and policy adherence.
---
# Yao et al. - "tau-bench: A Benchmark for Tool-Agent-User Interaction in Real-World Domains"

**Citation:** Shunyu Yao et al. ICLR 2025. arXiv:2406.12045.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2406.12045) and the ICLR 2025 proceedings
page (proceedings.iclr.cc/paper_files/paper/2025/hash/1b126cc38b8638e07bef37e7b2bb72bf-Abstract-Conference.html).

**Method summary:** Tests an agent across multi-turn conversations with a simulated user, armed
with domain-specific tools and a written policy it must follow, scored by comparing the resulting
database state against an annotated goal state - plus a `pass^k` metric measuring how *consistently*
an agent succeeds across repeated trials of the same task, not just whether it ever succeeds once.

**What it claims/shows:** Even strong function-calling models succeed on under 50% of tasks and are
markedly inconsistent across repeated trials (pass^8 under 25% in the retail domain) - policy
adherence and reliability are harder, more measurable problems than single-shot task success.

**Applies to Datapilot because:** it's cited for both WS7 (tool-agent interaction measurement) and
WS8 (policy adherence, per `RESEARCH_PLAN.md`'s WS8 reading list) - its `pass^k`-style consistency
metric is directly relevant to WS7's agent-task-success eval (does the ablation improve not just
whether a task ever succeeds, but how consistently), and its database-end-state scoring method is a
concrete, reusable pattern for WS7's "wrong or invalid writes" measurement.
