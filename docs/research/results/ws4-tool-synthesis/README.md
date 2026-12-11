---
status: draft
owner: research
last_reviewed: 2026-12-12
purpose: Index, how-to-reproduce and bug tracker for the WS4 tool and MCP-server generation study (sub-question 4).
---
# WS4: tool and MCP-server generation study

Tool-level grades (executed SQL vs gold): [analysis/tools-summary.md](analysis/tools-summary.md)

Server-level grades (63 generated MCP servers vs gold): [analysis/servers-summary.md](analysis/servers-summary.md)

LLM-judge review of generated SQL (tools and servers, gpt-6-luna): [analysis/judge-summary.md](analysis/judge-summary.md)

Evaluates how well the system turns a plain-language prompt into (a) one tool and (b) a complete
MCP server, against verified gold labels in `tests/evals/fixtures/ws4_tasks/` (per-tool tasks in
`<db>.json`, whole-server prompts in `mcp_servers/<db>.json`).

## Reproduce (one reusable script; no browser window, no AI tokens needed from the operator)

```
node tools/e2e/ws4_run.mjs login                       # signs in with ADMIN_EMAIL/ADMIN_PASSWORD from .env
node tools/e2e/ws4_run.mjs endpoints                   # stage 1: one endpoint per database (all tables, zero tools)
node tools/e2e/ws4_run.mjs tools [--dbs a,b] [--limit N] [--only id,id]   # stage 2: each tool prompt, one at a time
node tools/e2e/ws4_run.mjs servers [--dbs a,b] [--variant good|terse]      # stage 3: one endpoint per server prompt
node tools/e2e/ws4_run.mjs clean                       # strip every tool from the known endpoints
MSYS_NO_PATHCONV=1 node tools/e2e/ws4_api.mjs GET /v1/mcp-endpoints/<id>   # ad-hoc API call with the saved session
```
State (endpoint ids, URLs, tokens, session) lives in `.eval-backups/` (git-excluded). Results per run:
`docs/research/results/ws4-tool-synthesis/<run-id>/{tools,servers-<variant>}-<db>.json` plus
`errors.jsonl` (every non-success API call). `tools/e2e/draft_prompts.py` drafts without saving;
`.eval-backups/restore.sh <db>` restores a database from its local dump after write tests.

## Bugs found while running the study (tracker)

| # | Found | Bug | Status |
| --- | --- | --- | --- |
| 1 | 2026-12-11 | Drafter showed only privacy-filtered column names (no types, no foreign keys) and its prompt gave reasons to refuse (effects/undo wording), so name-related, join and delete tools were refused | fixed (740e70a, prompts v3) |
| 2 | 2026-12-11 | `tools.e2e.draft_prompts` dev tool did not import the table registry, so the LLM call crashed writing its cost record and the error was swallowed as "the model did not return any candidate tools" | fixed |
| 3 | 2026-12-12 | Creating an endpoint over a mixed-case schema (AdventureWorks) 500'd: auto-generated tool `get_Department` failed the tool-name pattern | fixed (generator snake_cases names) |
| 4 | 2026-12-12 | Endpoint creation auto-generates get/list/search tools for every table (18-146 per endpoint), which pollutes drafted-tool evaluation | worked around (`clean` stage); product change not made |
| 5 | 2026-12-12 | Stale schema snapshots lacked foreign-key delete rules, so effect flags claimed cascades that do not exist | fixed (snapshots refreshed; unknown no longer reported as cascade) |
| 6 | 2026-12-12 | Drafter output capped at 4,000 tokens would truncate whole-server drafts | fixed (16,000) |
