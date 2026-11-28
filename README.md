# Datapilot AI starter kit

What is in this kit
- `CLAUDE.md` — working rules Claude Code reads at the start of every session
- `KICKOFF_PROMPT.md` — the first prompt to paste into Claude Code
- `docs/` — product scope, architecture, contracts, ADRs and the first spec (SPEC-001),
  plus a backlog of all 15 v1 specs

How to start
1. Create an empty Git repository and copy this kit into its root (so `CLAUDE.md` and `docs/`
   are at the top level).
2. Commit it as the first commit: "Seed docs and Claude Code rules".
3. Open Claude Code in the repository and paste the prompt from `KICKOFF_PROMPT.md`.
4. Review its plan, approve it, and let it build SPEC-001.
5. For each next spec: make sure the spec file exists and has `status: approved`, then tell
   Claude Code "Implement SPEC-0NN. Follow CLAUDE.md."

From the first commit on, `docs/` in the repository is the source of truth. The Claude Docs
you wrote the ideas in are history; do not keep two copies in sync by hand.

Specs SPEC-002 to SPEC-015 are listed in `docs/specs/BACKLOG.md` with their scope. Turn each
into a full spec (use `docs/specs/_template.md`) and approve it before building it; write the
next two while the current one is being built.
