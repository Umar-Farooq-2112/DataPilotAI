---
status: approved
owner: product
last_reviewed: 2026-11-28
purpose: The exact v1 scope, what is deferred, and the "done when" checklist.
---
# v1 scope (prototype)

v1 proves one complete flow on PostgreSQL: **connect → learn the database (knowledge map) →
build agents, MCP tools and workflows → test on a copy → run with approvals.**

| Area | In v1 | Built as (so later versions extend it) |
| --- | --- | --- |
| Connect | PostgreSQL via connection string, SSL; separate read and write roles, both tested on connect | `Connector` interface |
| Understand (knowledge map) | Schema discovery; plain-English meaning of tables and columns; relationships (declared and inferred); business rules mined from data that the user confirms, edits or rejects; basic trends | Profilers and rule miners registered in lists; items stored with evidence and status |
| Suggest | Ideas for agents, MCP tools and workflows from the knowledge map; or a plain-English request | Suggester reads the knowledge map and the node catalog |
| Build | Workflows from 11 nodes: `schedule`, `manual`, `db_read`, `db_write`, `transform`, `ai_step`, `decide`, `condition`, `for_each`, `approval`, `notify`; visual graph + JSON editing; MCP tools generated from tables | `Block` interface + versioned workflow schema |
| Run | Durable engine: checkpoints, retries, crash resume, idempotent side effects, long waits for approval; schedule and manual runs | Block-agnostic engine; `Trigger` interface |
| Safety | Confirmed rules as guardrails; read-only by default; SQL validation; row and time limits; write preview + approval; internal write record (no undo, ADR-022); DELETE and DDL blocked | `PolicyRule` interface |
| Practice | Run on a copy of the database and report what would happen | `PracticeTarget` |
| Models | One unified LLM interface; providers: OpenAI, Azure OpenAI, Anthropic, Google Gemini, any OpenAI-compatible endpoint, Jev (decisions), and a fake provider for tests; routing by tier with fallback; cost ledger | `ModelProvider` interface; config-driven routes |
| Notifications | `notify` via email (SMTP; Mailpit locally), generic webhook, in-app | `NotificationChannel` interface (Slack/Teams later) |
| Deliver | MCP URL scoped to chosen tables: read tools, plus write tools only where rules are confirmed; writes use the same preview, policy and approval | `Channel` interface |
| UI | Connect, knowledge map, suggestions, workflow viewer, run timeline, approvals inbox, notifications, costs, LLM provider settings | Shared components; typed API client generated from OpenAPI |
| Docs | Spec-driven: every endpoint, node and provider is documented in `docs/`, checked in CI | |
| Ops | Single tenant, single admin user, Docker Compose | `tenant_id` on every table |

**Stubbed in v1** (interface exists, simple implementation): auth (single admin), budgets
(log only, no hard stop), evals (a few saved test runs per workflow).

**Not in v1:** MySQL · database-change triggers and incoming webhooks · chat widget and
per-customer data scoping · Slack and Teams · reports · drag-and-drop editor · multiple users
and roles · AWS deployment.

## v1 is done when
- [ ] The full demo works on the Pagila sample database with no manual fixes: connect →
      knowledge map with sensible rules → build an agent from a suggestion → practice run →
      launch → approve a write
- [ ] A generated MCP tool can be called from an MCP client
- [ ] The same workflow runs on at least two LLM providers by changing configuration only
- [ ] Chaos test: workers killed at random during 1,000 runs → 0 lost runs, 0 duplicate side effects
- [ ] Every run shows its cost per step in dollars
- [ ] Every v1 endpoint, node and provider has a doc, and CI confirms the OpenAPI spec matches the code
- [ ] Core modules have unit tests; the engine has integration and chaos tests in CI

## Later versions (for context only)
**v2 developer platform:** MySQL, REST API, SDKs, chat widget, per-customer data scoping,
database-change triggers and webhooks, budgets with hard stops, replay/fork, AWS.
**v3 team product:** Slack/Teams assistant, reports, data-quality agent, roles and
multi-tenant organizations, self-hosting, production monitoring.
