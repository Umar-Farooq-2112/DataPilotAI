---
status: approved
owner: docs
last_reviewed: 2026-11-28
purpose: Index of every doc and how the docs are organized.
---
# Documentation index

The docs are the source of truth for what Datapilot AI is and how it is built. Code that
disagrees with a doc is a bug in the code, unless the doc is changed first.

| Folder | What it holds |
| --- | --- |
| `product/` | Vision, v1 scope, glossary |
| `architecture/` | Overview (processes, modules, flows), data model, security |
| `api/` | API conventions, the planned endpoint index, `openapi.yaml` (generated), one doc per resource |
| `workflow/` | The workflow JSON format and one doc per node |
| `llm/` | The unified LLM interface, routing, one doc per provider |
| `engine/` | Durable execution, policy, approvals, undo, practice mode |
| `knowledge-map/` | What the analyzer extracts and how rules work |
| `testing/` | Test databases and the synthetic "Datapilot Store" database |
| `specs/` | Feature specs (`SPEC-0NN`), the template and the backlog |
| `adr/` | Architecture decision records |
| `runbooks/` | How to run, test and troubleshoot |
| `research/` | Research upgrade plan, audit, primers, paper notes, results and handoff notes; see also the [cross-database generalization study](research/CROSS_DB_STUDY.md) |

## Rules for docs
- Every doc starts with the front matter above: `status` (`draft`, `approved`, `implemented`),
  `owner` (module or area), `last_reviewed` (date), `purpose` (one sentence).
- `docs/api/openapi.yaml` and `docs/workflow/workflow.schema.json` are generated; never edit by hand.
- One file per resource, node, provider and module.
- Relative links must resolve; referenced code paths must exist (checked in CI).
- A pull request that changes behavior changes the matching doc in the same pull request.
