---
status: approved
owner: architecture
last_reviewed: 2026-11-28
purpose: Processes, modules, containers, dependency rules and the key flows of v1.
---
# Architecture overview

Datapilot is a **modular monolith**: one Python codebase, started as three processes
(`api`, `worker`, `mcp`) that share the same core modules, plus a Next.js `web` app.
Modules have strict boundaries so a module (for example a gateway) can later become its own
service without a rewrite. See [ADR-001](../adr/ADR-001-modular-monolith.md).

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
- The platform Postgres is also the job queue (`FOR UPDATE SKIP LOCKED`). No message broker in v1.

## Containers (Docker Compose, v1)
| Container | Runs | Port |
| --- | --- | --- |
| `web` | Next.js app | 3000 |
| `api` | FastAPI | 8000 |
| `worker` | Engine workers + scheduler (scalable) | — |
| `mcp` | MCP server | 8001 |
| `postgres` | Platform database (Postgres 16) | 5432 |
| `redis` | Cache, rate limits, short locks | 6379 |
| `minio` | S3-compatible storage for large step data | 9000 / 9001 |
| `sample-db` | Sample customer databases (Pagila, Chinook, ...) | 5433 |
| `practice-db` | Platform-controlled scratch server for practice-run copies (ADR-007, SPEC-012); in production a dedicated instance | 5434 |
| `mailpit` | Local SMTP catcher and web UI for email tests | 1025 / 8025 |

## Modules (`core/`)
Each module owns its tables and exposes only its public interface.

| Module | Responsibility | Owns |
| --- | --- | --- |
| `common` | Settings, ids, errors, time, db session, secrets store interface | — |
| `observability` | Structured logging, tracing, metrics helpers | — |
| `connectors` | `Connector` interface; `postgres/` implementation | — |
| `db_gateway` | The only path to customer databases: pooling, SQL validation, limits, write preview, apply, undo | `undo_log` |
| `llm_gateway` | Unified LLM interface, providers, routing, cache, cost ledger | `cost_entries`, `model_routes`, `model_prices`, `llm_providers` |
| `analyzer` | Schema snapshot, profiling, meanings, relationships, rule mining, trends | `schema_snapshots`, `knowledge_items` |
| `builder` | Suggestions; plain-English → workflow JSON; MCP tool generation | `suggestions` |
| `workflows` | Workflow schema, validation, versions, agents | `workflows`, `agents` |
| `blocks` | `Block` interface + the 11 built-in nodes (one file each) | — |
| `triggers` | `Trigger` interface; `schedule`, `manual` | `triggers` |
| `engine` | Runs, steps, queue, leases, retries, idempotency, resume | `runs`, `steps`, `step_queue`, `side_effects` |
| `policy` | `PolicyRule` interface; allow / approve / block; approvals | `approvals` |
| `undo` | Undo planning and execution | — (uses `undo_log`) |
| `practice` | Practice copies and reports | `practice_reports` |
| `notifications` | `NotificationChannel` interface; email, webhook, in-app | `notifications`, `notification_channels` |
| `channels` | `Channel` interface; MCP server | `channel_endpoints` |

### Dependency rules (enforced by import-linter in CI)
- `apps/*` may import `core/*`; `core/*` never imports `apps/*`.
- Only `core/db_gateway` and `core/connectors` connect to customer databases.
- Only `core/llm_gateway/providers/*` imports model SDKs.
- `engine` knows the `Block` interface, never a specific node.
- `common` imports nothing from other modules.

## Extension interfaces
Every future feature is a new implementation of one of these, not a change to the engine.
All methods are `async`.

```python
class Connector(Protocol):
    kind: str  # "postgres" (v1), "mysql" (v2)

    async def introspect(self) -> SchemaSnapshot: ...
    async def run_read(self, sql: ValidatedSQL, limits: Limits) -> ResultSet: ...
    async def preview_write(self, sql: ValidatedSQL) -> WritePreview: ...  # uncommitted transaction
    async def apply_write(self, preview_id: str, idem_key: str) -> WriteResult: ...
    async def make_practice_copy(self) -> "Connector": ...


class Block(Protocol):
    type: str  # "db_read", "ai_step", ...
    version: int
    config_schema: type[BaseModel]  # validated from workflow JSON

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict) -> StepResult: ...


class Trigger(Protocol):
    type: str  # "schedule", "manual" (v1)

    async def register(self, workflow_id: str, config: BaseModel) -> None: ...
    async def unregister(self, workflow_id: str) -> None: ...


class ModelProvider(Protocol): ...  # see docs/llm/interface.md


class NotificationChannel(Protocol):
    type: str  # "email", "webhook", "in_app" (v1)
    config_schema: type[BaseModel]

    async def send(self, msg: Notification, idem_key: str) -> SendResult: ...


class Channel(Protocol):
    type: str  # "mcp" (v1)

    async def expose(self, agent_id: str, scope: AccessScope) -> Endpoint: ...


class PolicyRule(Protocol):
    name: str

    async def evaluate(
        self, action: ProposedAction, ctx: PolicyContext
    ) -> Decision: ...  # allow | approve | block
```
**Contract rules:** nodes use `ctx.db` (gateway), `ctx.llm` (gateway) and
`ctx.side_effect(idem_key, fn)` (exactly-once wrapper); implementations are registered in one
registry per interface and looked up by `type` and `version`.

## Key flows

### Connect and build the knowledge map
1. User submits a connection; credentials go to the secrets store; the row stores references only.
2. DB gateway tests the read login (and confirms it cannot write) and the write login.
3. Analyzer (as an engine run) takes a schema snapshot, profiles data with bounded sampled
   queries, infers meanings (LLM, `mid` tier, using statistics and masked samples), relationships,
   rules and trends. Each result is a `knowledge_item` with evidence and status `suggested`.
4. User confirms, edits or rejects items. Confirmed rules become guardrails.
Details: [analysis](../knowledge-map/analysis.md).

### Suggest and build
1. Builder reads the knowledge map and the node catalog and proposes suggestions (agent, MCP tool,
   workflow), ranked by evidence-backed impact x confidence x feasibility, or takes a plain-English
   request.
2. The model returns workflow JSON; `workflows` validates it against node schemas, the real
   table-scoped SQL checker and policy (invalid output is retried with the errors, max 3 tries).
3. User reviews the graph, edits JSON if needed, saves a draft version.
Details: [suggestions and the builder](../knowledge-map/suggestions.md).

### Practice, publish, run
1. Practice: engine runs the workflow against a practice copy; a report lists every row it would
   change and every message it would send, with cost.
2. Publish: the workflow version becomes immutable; scheduler registers triggers.
3. Run: see [execution](../engine/execution.md).

### A live run with an approved write, then undo
```mermaid
sequenceDiagram
  participant S as Scheduler
  participant E as Engine worker
  participant P as Policy
  participant G as DB gateway
  participant C as Customer DB
  participant U as User (UI)
  S->>E: cron fires, run created
  E->>G: db_read (stuck orders)
  G->>C: SELECT (read login)
  E->>P: db_write 312 rows?
  P-->>E: approve (needs a human)
  E->>G: preview_write
  G->>C: dry run in a transaction, rollback
  E->>U: approval with row preview (step waits, no lease)
  U->>E: approve
  E->>G: apply_write (idempotency key)
  G->>C: undo log + write + commit
  U->>G: undo step
  G->>C: restore old values where unchanged
```

## Repository layout (target)
```
CLAUDE.md
apps/      api/ worker/ mcp/ web/
core/      common observability connectors db_gateway llm_gateway analyzer builder workflows
           blocks triggers engine policy undo practice notifications channels
migrations/  tests/{unit,integration,chaos,evals,llm_contract}/  tools/docs_check/
config/llm.yaml  deploy/docker-compose.yml  docs/  Makefile  pyproject.toml
```
