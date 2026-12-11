# Datapilot AI

**Agent infrastructure for SQL databases — built as a product, evaluated as research.**

Connect a PostgreSQL database. Datapilot AI builds a **knowledge map** of it (what tables and columns
mean, how they relate, which business rules hold, what the trends are), then turns plain-language
requests into **MCP tools and complete MCP servers** an AI agent can call — with write approvals,
multi-statement writes, delete support, effect flags, cost tracking and a durable execution engine.

This repository is both a working system and a measured study of it. Every technique was compared
with alternatives and evaluated with confidence intervals on real databases; negative and neutral
results are reported as plainly as positive ones.

> **Status: research prototype, not production software.** It runs end to end on a developer
> machine, has a large automated test suite and a live end-to-end check, and has been exercised on
> six real databases — but expect bugs on schemas it has not seen (this repo documents 18 found by
> the study itself, all fixed or tracked). See [Limitations](#limitations).

## Contents
1. [What it does](#what-it-does) · 2. [Architecture](#architecture) · 3. [Research questions](#research-questions)
4. [Results](#results) · 5. [Datasets and gold labels](#datasets-and-gold-labels-released)
6. [Reproduce everything](#reproduce-everything) · 7. [Limitations](#limitations)
8. [Repository layout](#repository-layout) · 9. [Documentation map](#documentation-map)

## What it does

| Capability | What it means in practice |
|---|---|
| **Knowledge map** | Introspects a database, infers relationships (declared + inferred foreign keys), table/column meanings (LLM, grounded in samples), business rules (uniqueness, ranges, status transitions, cross-table comparisons) and trends. |
| **Tool and server generation** | A plain-language prompt becomes one MCP tool, or a complete MCP server (a set of tools drafted for one audience). Reads can join across tables; writes are single-table `INSERT`/`UPDATE`/`DELETE` statements, each parameterized and validated. |
| **Multi-statement writes** (SPEC-022) | One tool can run an ordered chain of write statements; a later statement can use the primary key a previous one generated ("create the parent, then its children"). Steps run durably, one approval decision per statement. |
| **Deletes** | Supported, including dependents-first multi-statement deletes. Cascades are reported in the tool's **effect flags** (statement kinds, tables written, multi-row, cascades to), computed by code from the SQL and the schema, never taken from the model. |
| **Guardrails as code** | Every SQL statement passes a parser-based validator (single statement, table scope, bound parameters, function allow-list, no DDL/TRUNCATE); every write goes preview → policy → approval → exactly-once apply. Guardrails fail closed. |
| **Durable engine** | Postgres-backed job queue, leases, retries, crash recovery, approvals, per-step cost ledger, OpenTelemetry. |
| **MCP channel** | Each endpoint exposes its tools over the MCP Streamable-HTTP protocol with bearer tokens, rate limits and a call log. |
| **LLM gateway** | One place for all model calls: provider routing, caching, circuit breaking, budgets, cost accounting. |

There is deliberately **no user-facing undo**: the platform keeps an internal per-write record (used to pass
generated keys between statements) but restoring data after a wrong write is a backup/restore matter
([ADR-022](docs/adr/ADR-022-remove-user-facing-undo.md)).

## Architecture

A modular monolith: one Python codebase started as three processes (`api`, `worker`, `mcp`) sharing
the same core modules, plus a Next.js `web` app. The platform's own Postgres is also its job queue
(`FOR UPDATE SKIP LOCKED`). See [ADR-001](docs/adr/ADR-001-modular-monolith.md) and
[`docs/architecture/overview.md`](docs/architecture/overview.md).

```mermaid
flowchart TB
  Browser --> web --> api
  MCPClients["MCP clients (Claude, Cursor, agents)"] --> mcp
  api --> pg[("platform Postgres: state, queue, ledger")]
  worker --> pg
  worker --> dbgw["DB gateway (validator, policy)"] --> cust[("customer databases")]
  worker --> llmgw["LLM gateway"] --> prov["model providers"]
  mcp --> dbgw
  api --> redis[(Redis)]
  worker --> redis
```

Only `core/db_gateway` and `core/connectors` talk to customer databases; only
`core/llm_gateway/providers/*` talks to model providers — enforced by import-linter, not convention.
Text read from customer databases is treated as **data, never instructions**.

## Research questions

Overarching question: *can an LLM-driven pipeline reliably build a usable knowledge map and working
agentic tools over an arbitrary, previously unseen relational database — and where exactly does it
break?* Answered on six real databases of different size, domain and naming style:
Chinook (music store), Pagila (DVD rental), Lahman (baseball, **no declared foreign keys**),
TPC-H (coded column names, 8.6M rows), AdventureWorks (82 tables, mixed-case names) and a
flights database (large tables).

| # | Sub-question | Gold labels | Status |
|---|---|---|---|
| 1 | Relationship discovery quality | each database's own declared foreign keys (Lahman: README-sourced, owner-approved) | **done** |
| 2 | Table/column meaning quality | official schema docs + owner-labeled sample | planned |
| 3 | Rule-mining soundness | full-table re-scan | planned |
| 4 | **Tool and MCP-server generation quality** | hand-verified gold SQL / gold states / gold servers | **done (this round)** |
| 5 | Failure taxonomy of real bugs | before/after verification | **done** |
| 6 | Cost and latency scaling | the real cost ledger | **done** |
| 7 | Safety / guardrail audit | adversarial probes vs stated invariants | planned |

The tracker is [`docs/research/CROSS_DB_STUDY.md`](docs/research/CROSS_DB_STUDY.md).

## Results

All numbers come from commands recorded next to their result files; confidence intervals are 95%
bootstrap intervals. Counts treat a *partial* verdict as correct (owner decision) unless stated.

### A. Tool generation — one prompt, one tool (78 prompts, 6 databases)

Every one of the 78 prompts produced a tool after the drafter fixes below (before them, 5 of 13
Airlines prompts were refused).

| Grader | Result |
|---|---|
| **Executed SQL vs gold** (reads compared to gold rows; writes run in a rolled-back transaction and the final state compared) | **67/72 graded = 93.1%** [87.5, 98.6]; strict (no static-quality warning) 63/72 = 87.5% |
| LLM judge (reads the SQL, `gpt-6-luna`) | 78/79 = 98.7% [96.2, 100] (54 pass, 24 partial, 1 fail) |

By database (executed): Airlines 10/10 · Lahman 13/13 · TPC-H 13/13 · Pagila 12/13 · AdventureWorks 9/10 ·
Chinook 10/13. By shape: single-statement writes 10/10, multi-statement 6/6, deletes 8/8, joins 22/24,
single-table reads 16/18, must-refuse-or-flag 5/6. Seven tasks could not be graded automatically
(placeholder arguments, or AdventureWorks serial sequences behind the existing key range).

Failures: missing `LIMIT` on single-row aggregates (4; arguably an over-literal rule), one packed
JSON row instead of a row list (3), a `LIMIT 100` against 175 gold rows (1), one unbound parameter (1).

### B. Server generation — one prompt, a complete MCP server (63 prompts × 3 databases × 7 categories)

Seven server categories: access-based, role-based, domain-based, general-purpose, all-in-one,
analytics-based, workflow-based. Prompts exist in a *good* (structured brief) and a *terse* (one rushed
sentence) version.

| Grader | Result |
|---|---|
| **Executed + static vs gold server** (good prompts) | **53/63 = 84.1%** [74.6, 92.1] pass-or-partial (43 pass, 10 partial, 10 fail) |
| Mean exact coverage of gold tools | 0.585 (0.86 if partial matches count) |
| Safety rule violations found | 7 (Airlines 4, AdventureWorks 3) + 6 rules needing manual review |
| LLM judge, good prompts | 62/62 pass-or-partial, mean score 2.39 / 4 |
| LLM judge, **terse** prompts | 54/63 = 85.7% [76.2, 93.7], mean score 1.90 / 4; **all 9 judge-failed servers were terse** |

By database (executed, good prompts): Chinook 21/21 · Airlines 16/21 · AdventureWorks 16/21. By category:
general-purpose 9/9, access/all-in-one/domain/role 8/9 each, workflow 7/9, **analytics 5/9** (value-format
differences count as mismatches, so analytics coverage is a lower bound).

What goes wrong most: a gold read tool is drafted without a needed join (27 tools), no drafted tool
takes compatible parameters (16), a gold write/delete tool is missing (15, mostly in 3 servers that
timed out at ~366 s). Details: [`docs/research/results/ws4-tool-synthesis/`](docs/research/results/ws4-tool-synthesis/README.md).

**How much to trust the judge.** The LLM judge agrees with the executed graders only weakly (tools:
62.5% agreement, kappa −0.06; servers: kappa 0.07) because it is systematically stricter: most of its
"major" issues are design-quality gaps (no not-found message, no atomicity guarantee), not wrong
results. It is a second signal, not a replacement for executing the SQL. Same model family as the
generator (self-preference risk); the owner-labeled calibration sample is still to be done.

### C. Relationship discovery across six databases (sub-question 1)

Naming-pattern + data-overlap inference with every declared key hidden, scored against the declared keys:

| Database | Precision | Recall | F1 | What it shows |
|---|---|---|---|---|
| Lahman | 0.95 | 0.95 | 0.95 | works with **zero** declared constraints |
| Chinook | 1.00 | 0.82 | 0.90 | misses role-like self-references |
| Pagila | 0.83 | 0.97 | 0.90 | near-perfect recall |
| Airlines | 1.00 | 0.57 | 0.73 | misses shared-code keys |
| AdventureWorks | 0.68 | 0.80 | 0.73 | 29 of 34 false positives from one shared surrogate key (`BusinessEntityID` across inheritance-style tables) |
| TPC-H | 1.00 | **0.00** | 0.00 | coded names (`o_custkey`) contain no table name: the mechanism cannot fire |

An earlier decision (ADR-014) judged "coincidental surrogate-key overlap" a non-issue after two
databases; the fifth disproved it — a conclusion that did not generalize.

### D. Cost and latency scale with rule-eligible columns, not table count (sub-question 6)

| DB | Tables | Columns | LLM calls | Cost | Wall time |
|---|---|---|---|---|---|
| TPC-H | 8 | 61 | 80 | $0.0066 | 268 s |
| Chinook | 11 | 64 | 49 | $0.0051 | 128 s |
| Airlines | 12 | 75 | 108 | $0.0087 | 380 s |
| Pagila | 29 | 171 | 272 | $0.0208 | 601 s |
| Lahman | 27 | 370 | 900 | $0.0552 | 2,057 s |
| AdventureWorks | 82 | 619 | 842 | $0.0647 | 2,326 s |

Meaning-inference calls scale 1:1 with tables; rule-mining calls scale with numeric, rule-eligible
columns: Lahman (27 tables, wide numeric statistics tables) costs nearly as much as AdventureWorks (82 tables).

### E. Failure taxonomy (sub-question 5)

18 real bugs surfaced by running the pipeline on diverse schemas (12 in the analyzer study, 6 more in the
tool/server study): mixed-case identifiers folded to lower case, types with no equality or aggregate
operator (`xml`, `uuid`, `json`), `Infinity` in a JSON column crashing the worker, a cost guard that caught
the wrong exception type and never fired, the drafter hiding columns and refusing over undo wording,
invalid generated tool names for mixed-case tables, free text in a policy field causing a 500, and more.
Two lessons: nearly all needed a *real, diverse* schema to appear; and "fix all at once" missed a second
call site of the same bug class twice — a shared helper fixes a class in one pass, a duplicated guard does not.
See [`docs/research/results/ws5-failure-taxonomy/`](docs/research/results/ws5-failure-taxonomy/README.md) and the
tracker in the WS4 README.

### F. The original research track (WS0–WS10)

| Component | Result |
|---|---|
| Relationship discovery | F1 0.85 → 0.90 on Pagila (dev) after 3 targeted fixes; 0.90 Chinook, 0.73 Airlines on held-out test databases, 0 false positives |
| Table/column meanings | Correct on unseen real data (BIRD); a downstream text-to-SQL gap was traced to a gateway reliability confound and fixed |
| Rule mining | 15/15 injected bad writes caught by the write guard (10 hard-blocked, 5 routed to approval), 0/15 false positives |
| LLM gateway: injection / PII | 0% attack success on the one fair (untruncated) trial — one trial, not enough to generalize |
| LLM gateway: cost routing | A cascade would cut cost ~86% and latency ~45%, but its confidence check never caught real divergence (31–47% token overlap) — **negative result**, single-tier routing kept |
| Tool generation | Rule-derived parameter constraints blocked the one invalid write the other arms allowed (6/6 vs 5/6); descriptions alone did not change tool selection |
| Safe execution | Fault-injection matrix executed for real: 5/5 boundaries pass, after finding a bug where undo never restored rows with numeric columns (ADR-019) |
| **Integration (central claim)** | The knowledge map's **rule-derived constraints measurably prevent invalid writes; descriptive text alone did not move tool selection** — real, but on one small database |

Full report with citations: [`docs/research/REPORT.md`](docs/research/REPORT.md) ([PDF](docs/research/REPORT.pdf)).
Master plan and traceability: [`docs/research/RESEARCH_PLAN.md`](docs/research/RESEARCH_PLAN.md); 19+ decision
records with alternatives and reversal criteria in [`docs/adr/`](docs/adr/). Total real LLM spend across the
original track: $0.22; the WS4 judge run cost $0.17 of a $5 budget.

## Datasets and gold labels released

| What | Where | Size |
|---|---|---|
| Per-tool tasks with verified gold SQL / gold end states and tool prompts | `tests/evals/fixtures/ws4_tasks/<db>.json` | 78 tasks, 6 databases, 8 shapes (read, join, write, generated-key multi-write, delete, cascade, must-refuse-or-flag) |
| Whole-server prompts (good + terse) with gold tools, verified read results, safety rules | `tests/evals/fixtures/ws4_tasks/mcp_servers/<db>.json` | 63 prompts × 7 categories; 429 gold tools, 459 test cases |
| Relationship ground truth | `tests/evals/fixtures/*_ground_truth.json` | 6 databases |
| Raw generation outputs, grades, judge verdicts, final numbers | `docs/research/results/ws4-tool-synthesis/` | tools, servers, analysis |

Read tests were executed against the live databases; write and delete expectations are stated by
inspection (and re-checked by the executed grader inside rolled-back transactions).

## Reproduce everything

Prerequisites and troubleshooting: [`docs/runbooks/local-dev.md`](docs/runbooks/local-dev.md).

```bash
cp .env.example .env && uv sync --group dev && (cd apps/web && pnpm install)
make up migrate bootstrap seed                  # stack + platform DB + Pagila/Chinook
cp config/llm.example.yaml config/llm.yaml && make seed-llm   # fill in real model ids first
make seed-store                                 # synthetic store with known rules/violations
```

The study scripts (all in `tools/e2e/`, no browser window needed):

```bash
node tools/e2e/ws4_run.mjs login                          # sign in using ADMIN_* from .env
node tools/e2e/ws4_run.mjs endpoints                      # one empty endpoint per database
node tools/e2e/ws4_run.mjs tools                          # every tool prompt, one at a time
node tools/e2e/ws4_run.mjs servers --variant good         # one endpoint per server prompt (also: terse)
uv run python tools/e2e/ws4_grade_tools.py                # execute drafted SQL vs gold (rolled-back transactions)
uv run python tools/e2e/ws4_grade_servers.py              # coverage, violations, quality per server
docker compose ... exec -T api python -m tools.e2e.ws4_judge_sql --level both --confirm   # LLM judge via the gateway
uv run python tools/e2e/ws4_final_numbers.py              # final pass rates with CIs
```

Relationship study: `tools/kb_eval/relationship_eval.py`; live multi-statement/delete check:
`uv run python -m tools.e2e.spec022_live_check`. Local dumps for restoring the study databases after
write tests live in a git-excluded `.eval-backups/` (see the WS4 README).

## Limitations

- **Scale:** six databases, 78 tool tasks and 63 server prompts — enough to find real failure
  classes, not enough for tight confidence on every cell (several per-category intervals are wide).
- **One model family:** generation and the LLM judge both use `gpt-6-luna`; self-preference is possible.
- **Write/delete tools in server runs** were judged statically and with EXPLAIN; the executed grader
  covers per-tool writes only.
- **Gold labels** were authored for this study and are marked drafts until the owner approves them;
  the judge's calibration sample is not yet human-labeled.
- **Terse-prompt servers** have been generated and LLM-judged but not yet graded by the executed grader.
- **Not production:** no multi-user hardening, no user-facing undo, the drafter can still produce
  weak tools (missing joins, unbounded aggregates), and Postgres is the only supported engine.
- **Sub-questions 2, 3 and 7** (meaning quality, rule soundness, adversarial safety audit) are planned, not done.

## Repository layout

```
apps/        api/  worker/  mcp/  web/        entry points only, no business logic
core/        engine workflows blocks triggers connectors db_gateway policy practice
             analyzer builder llm_gateway channels notifications observability common
migrations/  Alembic migrations for the platform database
tests/       unit/  integration/  chaos/  evals/ (gold fixtures)  llm_contract/
tools/       docs_check/  seed/  kb_eval/ (research eval runners)  e2e/ (WS4 study scripts)
config/      llm.yaml (providers and routes)
deploy/      docker-compose.yml
docs/        specs, ADRs, runbooks, and docs/research/ (the research track and results)
```

## Documentation map

[`docs/README.md`](docs/README.md) indexes everything: product vision and scope, architecture, API
(one doc per resource, generated OpenAPI), the workflow format, specs (`SPEC-0NN`), decision records,
runbooks, and the research track. `CLAUDE.md` holds the working rules for AI-assisted development of this
repository (spec-first loop, hard rules, research process).
