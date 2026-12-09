# Datapilot AI

Datapilot AI is agent infrastructure for SQL databases. Connect a PostgreSQL database; the
platform builds a **knowledge map** of it (table and column meanings, relationships, business
rules, trends), suggests and builds **agents, MCP tools and workflows** on top, tests them on a
practice copy of the data, and runs them durably with approvals, undo and cost tracking.

Full product vision: [`docs/product/vision.md`](docs/product/vision.md). Full architecture:
[`docs/architecture/overview.md`](docs/architecture/overview.md).

## Architecture (v1)

A modular monolith: one Python codebase started as three processes (`api`, `worker`, `mcp`) that
share the same core modules, plus a Next.js `web` app. The platform's own Postgres is also its job
queue (`FOR UPDATE SKIP LOCKED`); no message broker in v1. See
[ADR-001](docs/adr/ADR-001-modular-monolith.md).

```mermaid
flowchart TB
  Browser --> web --> api
  MCPClients["MCP clients (Claude, Cursor, chatbots)"] --> mcp
  api --> pg[("platform Postgres: state, queue, ledger")]
  worker --> pg
  worker --> dbgw["DB gateway"] --> cust[("customer database")]
  worker --> llmgw["LLM gateway"] --> prov["model providers"]
  mcp --> dbgw
  api --> redis[(Redis)]
  worker --> redis
  worker --> s3[("object storage: MinIO / S3")]
```

- **api** handles HTTP for the UI: validates, saves, enqueues. No business logic in routes.
- **worker** executes everything durable: runs, steps, analysis, builds, the scheduler.
- **mcp** serves MCP endpoints through the same DB gateway and policy checks.
- Only `core/db_gateway`/`core/connectors` talk to customer databases; only
  `core/llm_gateway/providers/*` talks to model providers — enforced by import-linter, not
  convention.

## Reproducing this locally

Full prerequisites and troubleshooting: [`docs/runbooks/local-dev.md`](docs/runbooks/local-dev.md).
The short version:

```bash
cp .env.example .env            # fill in real values; .env is git-ignored
uv sync --group dev             # Python deps + dev tools
cd apps/web && pnpm install && cd ../..

make up                         # builds and starts all services
make migrate                    # applies the platform-database migrations
make bootstrap                  # creates the default tenant/project (idempotent)
make seed                       # loads Pagila + Chinook into sample-db

cp config/llm.example.yaml config/llm.yaml   # git-ignored; fill in real model ids/prices
make seed-llm                   # loads providers/routes/prices (idempotent)

make seed-store                 # generates the synthetic Datapilot Store (known rules + violations)
```

Open `http://localhost:3000`. See the runbook for creating an admin user, connecting a database,
and driving an analysis run through the API.

## The research track

Every technique in the analyzer, builder, LLM gateway and engine is justified by literature,
compared with alternatives, and measured against a held-out test split — not assumed to work
because it looked reasonable. The full report, with real numbers and full citations, is
[`docs/research/REPORT.md`](docs/research/REPORT.md) ([PDF](docs/research/REPORT.pdf)). The
master plan and traceability matrix are in
[`docs/research/RESEARCH_PLAN.md`](docs/research/RESEARCH_PLAN.md).

**Results summary** (every number sourced to a specific handoff note, ADR, or results file — see
the report for the full evaluation and limitations):

| Component | Result |
|---|---|
| Relationship discovery | F1 0.85 → 0.90 on Pagila (dev) after 3 targeted fixes; F1 0.90 (Chinook, test) and 0.73 (airlines, test), 0 false positives on either test database |
| Table/column meanings | Correct on unseen real data (BIRD); a downstream text-to-SQL accuracy gap traced to a gateway reliability confound, not to the descriptions themselves, and fixed |
| Rule mining | 15/15 injected bad writes caught by the write-guard (10/10 hard-blocked, 5/5 routed to approval), 0/15 false positives; found and fixed a real defense-in-depth gap along the way |
| LLM gateway: injection/PII | 0% attack success on the one genuinely fair (untruncated) trial run so far — one trial, not yet enough to generalize |
| LLM gateway: cost/routing | A real cascade would cut cost ~86% and latency ~45%, but its cheap escalation check never caught real output divergence (31-47% token-overlap) — kept single-tier routing until a working safety check exists |
| Tool generation | Rule-derived parameter constraints blocked the one invalid write schema-only and description-only arms let through (6/6 vs. 5/6 task success); descriptive text alone didn't move tool selection on this suite |
| Safe execution | Fault-injection matrix executed for real (not just built): 5/5 boundaries pass, after finding and fixing a real bug where undo silently never restored any row with a numeric column |
| **Integration (central claim)** | **The knowledge map's rule-derived constraints measurably prevent invalid writes; its descriptive text alone did not move tool selection on this suite** — real, but on one small database and 6 tasks |

Total real LLM spend across every workstream: **$0.2186**.

## Repository layout

```
apps/        api/  worker/  mcp/  web/        entry points only, no business logic
core/        engine workflows blocks triggers connectors db_gateway policy undo practice
             analyzer builder llm_gateway channels notifications observability common
migrations/  Alembic migrations for the platform database
tests/       unit/  integration/  chaos/  evals/  llm_contract/
tools/       docs_check/  datapilot_store/  seed/  kb_eval/ (research eval runner)
config/      llm.yaml  (providers and routes)
deploy/      docker-compose.yml
docs/        specs, ADRs, runbooks, and docs/research/ (this track)
```

## Working on this repository

`CLAUDE.md` holds the working rules for Claude Code sessions on this repo: the spec-first loop,
hard rules (gateway isolation, fail-closed guardrails, async everywhere), and the research-track
process above. `docs/README.md` is the index of everything under `docs/`.
