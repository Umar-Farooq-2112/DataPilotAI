---
status: approved
owner: specs
last_reviewed: 2026-11-30
purpose: Ordered list of the 15 v1 specs with scope, contracts and key acceptance points; each is expanded into a full spec before it is built.
---
# v1 spec backlog

Build order: 001 → 002 → (003, 004, 005, 006 in parallel) → 007 → 008 → 009 → 010 → 011 → 012 →
013 → 014 → 015. Each spec includes its own UI page and docs. Before building a spec, expand its entry
here into `SPEC-0NN-<name>.md` using [_template.md](_template.md) and set `status: approved`. Write the
next two specs while the current one is being built.

| Spec | Name | Depends on | Status |
| --- | --- | --- | --- |
| 001 | [Foundation](SPEC-001-foundation.md) | none | implemented |
| 002 | [Platform data model](SPEC-002-platform-data-model.md) | 001 | implemented |
| 003 | [Web app shell](SPEC-003-web-app-shell.md) | 001 | implemented |
| 004 | [LLM gateway](SPEC-004-llm-gateway.md) | 001, 002 | implemented |
| 005 | [Connections and DB gateway](SPEC-005-connections-and-db-gateway.md) | 001, 002 | implemented |
| 006 | [Workflow schema and node catalog](SPEC-006-workflow-schema-and-nodes.md) | 001, 002 | implemented |
| 007 | [Durable engine](SPEC-007-durable-engine.md) | 004, 005, 006 | implemented |
| 008 | [Knowledge map](SPEC-008-knowledge-map.md) | 004, 005 | implemented |
| 009 | [Policy, approvals and undo](SPEC-009-policy-approvals-undo.md) | 005, 007, 008 | implemented |
| 010 | [Notifications](SPEC-010-notifications.md) | 007 | implemented |
| 011 | [Builder and suggestions](SPEC-011-builder-and-suggestions.md) | 004, 006, 008 | implemented |
| 012 | [Practice runs](SPEC-012-practice-runs.md) | 007, 009 | implemented |
| 013 | MCP channel | 005, 008, 009 | backlog |
| 014 | [Costs and observability](SPEC-014-costs-and-observability.md) | 004, 007 | implemented |
| 015 | v1 hardening and demo | all | backlog |

---

## SPEC-002 Platform data model
**Delivers:** Alembic migrations for every table in `docs/architecture/data-model.md`; SQLAlchemy models;
prefixed-ULID id generation; `tenant_id`/`created_at`/`updated_at` on every table; a default tenant,
project and admin seed; the `SecretsStore` interface with a local encrypted-file implementation;
`audit_log` helper. **Contracts:** updates `data-model.md` with exact types and constraints.
**Key acceptance:** migrations up/down on a clean database; every table has `tenant_id`; unique
constraints on `side_effects.idem_key` and `runs.idempotency_key` enforced; secrets round-trip and are
never logged.

## SPEC-003 Web app shell
**Delivers:** Next.js layout, navigation, auth guard, shared components, API client generated from
OpenAPI, loading/error states; single-admin login (`POST /v1/auth/login`, `/logout`, `GET /v1/auth/me`),
session cookie, rate-limited login. **Key acceptance:** unauthenticated users are redirected to login;
the generated client is current in CI; Playwright test for login and navigation. **Note:** the UI
parts of SPEC-004 (provider settings page) and SPEC-005 (connection pages) build on this spec's
`require_admin` dependency, generated-client pattern (`apps/web/src/api/`) and shared component
library (`apps/web/src/components/ui/`); their placeholder pages already exist under `apps/web/app/(app)/`.

## SPEC-004 LLM gateway
**Delivers:** everything in `docs/llm/interface.md`: types, provider interface, gateway pipeline,
routing from `model_routes`, fallback, circuit breaker, Redis cache, structured-output repair, cost
ledger and `model_prices`, adapters for `openai`, `azure_openai`, `anthropic`, `gemini`,
`openai_compatible`, `jev`, `fake`; `config/llm.yaml` seeding; provider settings page; docs per provider.
**Contracts:** `GET /v1/llm/providers`, `PUT /v1/llm/providers/{name}`, `POST .../health`,
`GET/PUT /v1/llm/routes`. **Key acceptance:** the contract suite passes for every provider with
recorded fixtures; the same request runs on two providers by changing routes only; fallback and
circuit breaker behave per the error table; cost entries match usage; errors and logs contain no keys.

## SPEC-005 Connections and DB gateway
**Delivers:** `Connector` interface and Postgres implementation; create/list/get/delete/test
connection endpoints; credentials in the secrets store; verification that the read login cannot write;
SQL validation with sqlglot (allow-list, single statement, bound parameters, dangerous functions
blocked); row, time and `EXPLAIN` cost limits; connection pooling per customer database (max 5);
read path `run_read`; connection pages. **Key acceptance:** a connection to Pagila tests `ready`; a
read login with write rights is rejected; injection and multi-statement attempts are blocked; limits
are enforced; the gateway is the only code importing `psycopg` for customer databases.

## SPEC-006 Workflow schema and node catalog
**Delivers:** Pydantic workflow model, JSON Schema generation (`workflow.schema.json`), validation
(unique ids, edges, reachability, cycles, path references, node configs), `schema_version` migrations
framework, the `Block` interface and registry, config schemas and docs for all 11 nodes (no execution
yet), `GET /v1/nodes`, `POST /v1/workflows/validate`. **Decides:** ADR-004 expression language and
`for_each` semantics. **Key acceptance:** the example in `docs/workflow/schema.md` validates; each
invalid-case fixture fails with a useful error; every node has a doc and the node-coverage check passes.

## SPEC-007 Durable engine
**Delivers:** everything in `docs/engine/execution.md`: runs, steps, queue, leases, heartbeat, reaper,
retries, `ctx.side_effect`, scheduler with advisory lock, manual runs, cancellation; node
implementations for `schedule`, `manual`, `db_read`, `transform`, `condition`, `for_each`, `ai_step`,
`decide`; run list and run timeline pages. Consumes the `(type, version)` node registry and
`NodeSpec`/`Block`/`StepContext` interfaces from SPEC-006 (`core/blocks/registry.py`): it implements
`StepContext` for real and fills in each node's `run`, replacing the `NotImplementedYet("SPEC-007")`
placeholders, without changing the registered config/output models. **Key acceptance:** crash-resume
test; the chaos test from the doc at a smaller scale (100 runs) in CI and 1,000 runs nightly; engine
overhead p95 < 10 ms per step; scheduler never double-fires.

## SPEC-008 Knowledge map
**Delivers:** everything in `docs/knowledge-map/analysis.md`: schema snapshot, bounded profiling,
meaning inference, relationships, rule mining for the six rule types, trends, re-analysis carry-over;
the Datapilot Store generator and ground truth; knowledge-map pages (tables, relationships, rules with
confirm/edit/reject, trends). **Contracts:** `POST /v1/connections/{id}/analyze`,
`GET /v1/connections/{id}/knowledge-map`, `GET /v1/knowledge-items`, `PATCH /v1/knowledge-items/{id}`.
**Key acceptance:** rule precision/recall thresholds from `docs/testing/datapilot-store.md`; no
unbounded queries (tested); masked samples only; analysis is a durable run with cost shown.

## SPEC-009 Policy, approvals and undo
**Delivers:** everything in `docs/engine/policy-approvals-undo.md`: policy rules, write preview, apply
with re-check, undo log written in the same transaction, undo with compare-and-set, approvals inbox;
`db_write` and `approval` node implementations. **Decides:** ADR-008, ADR-009, ADR-011.
**Contracts:** `GET /v1/approvals`, `POST /v1/approvals/{id}/decide`, `POST /v1/steps/{id}/undo`.
**Key acceptance:** DELETE/DDL blocked; a write violating a confirmed rule is blocked with an
explanation; approval pauses without holding a worker; exactly-once under crash (chaos); undo skips
and reports rows changed since.

## SPEC-010 Notifications
**Delivers:** `NotificationChannel` interface; `notify` node; email via SMTP (Mailpit locally),
generic webhook with `Idempotency-Key`, in-app inbox; channel settings and notifications pages.
**Contracts:** `GET/POST /v1/notification-channels`, `GET /v1/notifications`,
`POST /v1/notifications/{id}/read`. **Key acceptance:** each channel delivers in an integration test;
a duplicate send after a simulated crash is de-duplicated by key; secrets in channel config are refs.

## SPEC-011 Builder and suggestions
**Delivers:** suggestions of kind `agent`, `mcp_tool` and `workflow` from confirmed knowledge items;
plain-English request → workflow JSON with schema validation and repair retries (max 3);
`POST /v1/suggestions/{id}/build`, `POST /v1/agents/generate`; agents API (`POST/GET /v1/agents`,
`PUT /v1/agents/{id}/workflow`, `POST .../run`, `.../publish`, `.../pause`); suggestions page and
visual workflow graph (React Flow) with JSON editing. **Key acceptance:** every generated workflow
validates and respects confirmed rules; invalid model output is repaired or fails clearly; published
versions are immutable.

## SPEC-012 Practice runs
**Delivers:** `PracticeTarget` and the copy strategy (decides ADR-007), practice mode in the engine
(approvals auto-granted and recorded, notifications captured), the "what would happen" report and its
page. **Contracts:** `POST /v1/agents/{id}/practice`, `GET /v1/runs/{id}/practice-report`.
**Key acceptance:** a practice run never changes the source database (verified by checksum before and
after); the report lists every changed row and captured message with cost.

## SPEC-013 MCP channel
**Delivers:** MCP tool generation from tables (read tools; write tools only where relevant rules are
confirmed), the MCP server process, scoped access tokens, the same policy, approval and undo path for
write tools; endpoint management API and page. **Contracts:**
`POST/GET/PATCH/DELETE /v1/mcp-endpoints[/{id}]`, `POST .../rotate-token`, `GET .../calls`,
`POST .../test-call`; the Streamable HTTP server at `{MCP_PUBLIC_URL}/mcp/{endpoint_id}`.
**Key acceptance:** an MCP client can list and call tools; a token only reaches its chosen tables;
write tools obey policy and create approvals; tool inputs are validated and bound.

## SPEC-022 Multi-statement write tools (added after v1 planning)
**Delivers:** MCP write tools with several INSERT/UPDATE/DELETE statements run as chained durable steps,
primary-key value passing between them, DELETE, effect flags, optional approval and row cap.
**Decides:** ADR-020, ADR-021. **Follow-ups (not built):** atomic all-or-nothing multi-statement writes;
cascade capture for undo (rows changed by `ON DELETE CASCADE`/`SET NULL`/`SET DEFAULT`).

## SPEC-014 Costs and observability
**Delivers:** cost APIs and dashboard (`GET /v1/costs?group_by=`), per-run and per-step cost views,
budgets (log only) and alerts in the UI, OpenTelemetry traces across api/worker/mcp, the Grafana
profile (`observability` compose profile). **Key acceptance:** ledger totals match provider usage in
the reconciliation test; a run's trace shows every step, database call and model call.

## SPEC-015 v1 hardening and demo
**Delivers:** the chaos test at 1,000 runs, the end-to-end demo script on Pagila (connect → knowledge
map → build → practice → launch → approve → undo → MCP call → cost view), the prompt-injection and
guardrail red-team suite results, performance measurements, docs completeness pass, README and demo
video script. **Key acceptance:** every item in `docs/product/scope-v1.md` "v1 is done when" is checked.
