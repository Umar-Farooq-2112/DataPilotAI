---
status: implemented
owner: platform
last_reviewed: 2026-11-28
purpose: Build the runnable skeleton: repo, containers, tooling, health endpoints, CI and the docs checks.
---
# SPEC-001: Foundation

**Status:** implemented
**Depends on:** none
**Modules touched:** repository skeleton, `apps/*`, `core/common`, `core/observability`, `tools/docs_check`, `deploy`

## Goal
A clean repository where `make up` starts the whole v1 stack, `make check` verifies code and docs, and
CI enforces both, so every later spec starts from a skeleton that polices itself. No product logic.

## Behavior
A developer clones the repo, copies `.env.example` to `.env`, runs `make up seed migrate`, and opens
`http://localhost:3000`, which shows the API status. They run `make check` and it passes. Changing
code without updating a required doc (or the reverse) makes `make check` and CI fail with a clear message.

## Requirements
**R1 Repository skeleton.** Create the directories in `docs/architecture/overview.md` ("Repository
layout"). Python source root: `core/` and `apps/` as importable packages (`core`, `apps`). Empty
modules get an `__init__.py` and a short module docstring stating the module's job from the architecture doc.

**R2 Tooling.**
- Python 3.12 managed with `uv`; one `pyproject.toml` at the root. Dependencies limited to the stack
  in `CLAUDE.md` (FastAPI, Pydantic v2, pydantic-settings, SQLAlchemy 2, Alembic, psycopg 3, redis,
  boto3 or aioboto3 for S3, uvicorn, structlog or stdlib JSON logging, OpenTelemetry API only, and
  dev tools: pytest, pytest-asyncio, testcontainers, ruff, mypy, import-linter, pre-commit).
- `ruff` (lint + format), `mypy --strict`, `import-linter` configured (R14), pre-commit hooks.
- `apps/web`: Next.js (App Router) + TypeScript strict + Tailwind, managed with `pnpm`; ESLint,
  Prettier, `tsc --noEmit`, Playwright.

**R3 Containers.** `deploy/docker-compose.yml` defines `web`, `api`, `worker`, `mcp`, `postgres`
(16), `redis`, `minio`, `sample-db` (Postgres 16, port 5433) and `mailpit`, with ports as in
`docs/architecture/overview.md`, healthchecks on every service, named volumes, and a root
`.env.example` documenting every variable. One backend Dockerfile builds `api`, `worker` and `mcp`
(different commands). Services wait for healthy dependencies.

**R4 Settings.** `core/common/settings.py` uses pydantic-settings. Required variables fail fast at
startup with a clear message. At minimum: `APP_ENV` (`local|test|prod`), `LOG_LEVEL`, `LOG_LLM_CONTENT`
(default false), `DATABASE_URL`, `REDIS_URL`, `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`,
`S3_BUCKET`, `SECRETS_BACKEND` (`local_file`), `SECRETS_FILE`, `SECRETS_MASTER_KEY`, `SMTP_HOST`,
`SMTP_PORT`, `SAMPLE_DB_HOST`, `SAMPLE_DB_PORT`, `DP_READER_PASSWORD`, `DP_WRITER_PASSWORD`. No secret
has a default that works in production.

**R5 Logging.** `core/observability/logging.py` emits structured JSON logs with fields `ts`, `level`,
`msg`, `module`, and, when known, `tenant_id`, `run_id`, `step_id`, `request_id` (via context
variables). The API adds a request-id middleware: reads or creates `X-Request-Id`, returns it in the
response, and includes it in logs and error envelopes.

**R6 API app.** `apps/api` exposes a FastAPI app factory with:
- `GET /healthz` → `200 {"status":"ok"}` (process is alive; no dependency checks).
- `GET /readyz` → `200 {"status":"ready","checks":{"postgres":"ok","redis":"ok"}}`, or `503` with
  `{"status":"degraded","checks":{...}}` naming the failing dependency.
- `GET /v1/system/info` → `200 {"name":"datapilot","version":"...","git_sha":"...","env":"local"}`.
- The error envelope from `docs/api/README.md` for validation errors and unknown routes.
- `make openapi` writes `docs/api/openapi.yaml` from the app.

**R7 Worker and MCP processes.** `apps/worker` starts, connects to Postgres and Redis, logs a JSON
heartbeat every 10 s, and exits cleanly within 5 s of SIGTERM. `apps/mcp` starts an HTTP server with
`GET /healthz` and no tools yet.

**R8 Platform database.** Alembic configured against `DATABASE_URL`; `migrations/versions/0001_baseline.py`
creates nothing but proves the pipeline. `make migrate` is idempotent; `alembic downgrade base` works.
A shared async session factory lives in `core/common/db.py` (the only place that creates the platform engine).

**R9 Sample databases.** `make seed` downloads (into `.cache/`, git-ignored) and loads **Pagila** and
**Chinook** into `sample-db` as separate databases, then creates roles `dp_reader` (SELECT only) and
`dp_writer` (SELECT, INSERT, UPDATE, DELETE and sequence USAGE; no TRUNCATE, no DDL; see SPEC-022 R12) on each, with passwords from `.env`.
`make seed-large` additionally loads the 3-month Postgres Pro airlines demo. Sources and licenses are
listed in `docs/testing/test-databases.md`; scripts verify checksums where the source provides them.

**R10 Web app.** `apps/web` renders one page showing "API: ready" or the failing check, fetched from
`/readyz` through an API client generated from `docs/api/openapi.yaml` (`make client`).

**R11 Tests.** pytest with fixtures that start Postgres and Redis through testcontainers.
Unit tests: settings validation (missing required variable fails with the variable's name), JSON
log format and context fields, request-id middleware, error envelope. Integration tests: `/readyz`
with dependencies up and with each stopped; worker heartbeat and graceful shutdown; migration up/down;
seed roles (`dp_reader` cannot INSERT; `dp_writer` can UPDATE; `dp_writer` can DELETE; neither can CREATE TABLE).
One Playwright smoke test for the web page.

**R12 CI.** `.github/workflows/ci.yml`, on pull requests and pushes to `main`, runs jobs: lint
(ruff, ESLint, Prettier check), types (mypy, tsc), unit tests, integration tests (services via
containers), web tests, docs-check, and `docker compose build`. Dependencies are cached. A pull
request must mention a spec id (`SPEC-0NN`) in its description (checked by `docs-check`).

**R13 Docs checks (`tools/docs_check/`).** Python scripts, each runnable alone and via
`make docs-check`, exiting non-zero with a clear message on failure:
1. *Headers:* every `docs/**/*.md` has front matter with `status`, `owner`, `last_reviewed`, `purpose`.
2. *Links and paths:* relative links resolve; code paths in backticks that look like repo paths
   (`core/...`, `apps/...`, `tools/...`) exist, unless the doc is marked `status: draft`.
3. *OpenAPI freshness:* regenerate the spec in memory and diff against `docs/api/openapi.yaml`.
4. *Endpoint doc coverage:* for each operation in `openapi.yaml`, `docs/api/endpoints/*.md` has a
   section titled `## <METHOD> <path>` containing the headings `### Request`, `### Response` and
   `### Errors`. Health routes are covered in `docs/api/endpoints/system.md`.
5. *Field tables:* every property of a request or response schema appears in the matching field table.
6. *Node and provider coverage:* for every registered block type, `docs/workflow/nodes/<type>.md`
   exists; for every registered provider kind, `docs/llm/providers/<kind>.md` exists. (Registries are
   empty in SPEC-001, so these pass vacuously; they must be implemented and tested with fixtures.)
7. *Spec reference:* in CI, the pull request description contains `SPEC-\d{3}` for a spec whose
   status is `approved` or `implemented`.
8. *Migrations:* a single Alembic head; upgrade then downgrade works on a test database.
Each checker has tests using small fixture directories that make it fail on purpose.

**R14 Import linter.** `.importlinter` (or `pyproject`) contracts: `core` must not import `apps`;
`core.common` imports no other `core` module; model SDKs (`openai`, `anthropic`, `google.genai`,
`google.generativeai`) may be imported only by `core.llm_gateway.providers`; `psycopg` may be imported
only by `core.connectors` and `core.common.db`. Contracts pass now and fail when violated (tested).

**R15 Makefile.** Targets: `up`, `down`, `logs`, `seed`, `seed-large`, `migrate`, `openapi`, `client`,
`fmt`, `lint`, `types`, `test`, `test-unit`, `test-int`, `docs-check`, `check` (lint + types + test +
docs-check). `make help` lists them.

**R16 Docs.** Write `docs/runbooks/local-dev.md` (prerequisites, first run, ports, resetting the
environment, troubleshooting), `docs/runbooks/testing.md` (test types and how to run them) and
`docs/api/endpoints/system.md` (the three routes, in the endpoint doc format). Update `CLAUDE.md`'s
command list if any name changed.

## Contracts
- **API:** `GET /healthz`, `GET /readyz`, `GET /v1/system/info` → `docs/api/endpoints/system.md`.
- **Data:** baseline migration only; no tables.
- **Interfaces:** none yet beyond empty packages.

## Acceptance criteria
1. **Given** a clean clone with Docker and a filled `.env`, **when** I run `make up`, **then** all nine
   services report healthy within 120 seconds.
2. **Given** the stack is up, **when** I call `GET /healthz`, **then** I get `200 {"status":"ok"}`;
   **when** I call `GET /readyz`, **then** I get `200` listing postgres and redis as `ok`; **when** I stop
   redis and call `/readyz`, **then** I get `503` naming redis.
3. **Given** the stack is up, **when** I call `GET /v1/system/info`, **then** the response matches
   `docs/api/endpoints/system.md` and `docs/api/openapi.yaml` includes the route.
4. **Given** a running worker, **when** 25 seconds pass, **then** at least two JSON heartbeats are
   logged; **when** I send SIGTERM, **then** it exits within 5 seconds with code 0.
5. **Given** an empty platform database, **when** I run `make migrate` twice, **then** both succeed and
   `alembic downgrade base` followed by `upgrade head` also succeeds.
6. **Given** `make seed` has run, **then** `dp_reader` can SELECT but not INSERT on Pagila and Chinook;
   `dp_writer` can UPDATE and DELETE but cannot CREATE TABLE.
7. **Given** the stack is up, **when** I open `http://localhost:3000`, **then** it shows "API: ready".
8. **Given** a request with no `X-Request-Id`, **then** the response includes one, and the same id
   appears in the log line for that request.
9. **Given** a missing required environment variable, **when** a service starts, **then** it exits
   non-zero with a message naming the variable.
10. **Given** a clean checkout, **when** I run `make check`, **then** it passes.
11. **Given** each of these deliberate breakages, **then** `make check` (or its `docs-check` part)
    fails with a message naming the problem: a doc without front matter; a broken relative link; a
    stale `openapi.yaml`; an endpoint with no doc section; a schema property missing from the field
    table; an import of `openai` outside `core.llm_gateway.providers`; two Alembic heads.
12. **Given** a pull request, **then** CI runs every job in R12 and fails if the description has no spec id.
13. **Given** the repository, **then** no secrets are committed (`.env` is git-ignored; `.env.example`
    contains placeholders only).

## Out of scope
Any business logic; tables beyond the baseline; authentication (SPEC-003); the observability stack
(Grafana, Tempo, Prometheus, Loki: SPEC-014); the LLM gateway; MySQL; deployment to the cloud.

## Test plan
Unit and integration tests as in R11 and R13; the checkers' own tests use fixtures. Databases used:
Pagila and Chinook (seeded); platform Postgres and Redis through testcontainers.

## Docs to update
`docs/runbooks/local-dev.md`, `docs/runbooks/testing.md`, `docs/api/endpoints/system.md`,
`docs/api/openapi.yaml` (generated), `CLAUDE.md` (commands, if changed), this spec (status →
`implemented`, with links to code and tests).

## Open questions
None.

## Implemented
- **Settings and DB session:** `core/common/settings.py`, `core/common/db.py`, `core/common/redis.py`
  (tests: `tests/unit/common/test_settings.py`).
- **Logging:** `core/observability/logging.py` (tests: `tests/unit/observability/test_logging.py`).
- **API app:** `apps/api/app.py`, `apps/api/main.py`, `apps/api/middleware.py`, `apps/api/errors.py`,
  `apps/api/routes/system.py` (tests: `tests/unit/api/test_system_routes.py`,
  `tests/integration/test_readyz.py`).
- **Worker:** `apps/worker/main.py` (tests: `tests/integration/test_worker.py`).
- **MCP:** `apps/mcp/main.py`.
- **Migrations:** `migrations/env.py`, `migrations/versions/0001_baseline.py` (tests:
  `tests/integration/test_migrations.py`).
- **Seed:** `tools/seed/` (tests: `tests/integration/test_seed_roles.py`).
- **Docs checks:** `tools/docs_check/` (tests: `tools/docs_check/tests/`).
- **Import boundaries:** `.importlinter` contracts in `pyproject.toml` (tests:
  `tests/unit/test_import_linter_contracts.py`).
- **Containers:** `deploy/docker-compose.yml`, `deploy/Dockerfile`, `apps/web/Dockerfile`.
- **Web:** `apps/web/` (Next.js; test: `apps/web/tests/auth-guard.spec.ts`, replacing the original
  smoke test once SPEC-003 added real pages to check).
- **CI:** `.github/workflows/ci.yml`.
