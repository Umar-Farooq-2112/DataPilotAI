---
status: implemented
owner: platform
last_reviewed: 2026-11-30
purpose: How to run Datapilot AI locally, reset the environment and troubleshoot common problems.
---
# Local development

## Prerequisites
- Docker and Docker Compose v2 (`docker compose version`).
- [uv](https://docs.astral.sh/uv/) for Python 3.12 (`uv python pin 3.12` is run for you by `uv sync`).
- Node.js 22+ and [pnpm](https://pnpm.io/) (for `apps/web`, and for `make client`/`make fmt`/`make lint`/`make types` on the web side).
- GNU Make.

## First run
```bash
git clone <repo>
cd datapilot-ai
cp .env.example .env            # fill in real values; .env is git-ignored
# generate SECRETS_MASTER_KEY and put it in .env (see docs/architecture/secrets.md):
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
uv sync --group dev             # Python deps + dev tools
cd apps/web && pnpm install && cd ../..   # web deps

make up                         # builds and starts all ten services
make migrate                    # applies the Alembic migrations (platform tables)
make bootstrap                  # creates the default tenant and project (idempotent)
make seed                       # downloads and loads Pagila + Chinook into sample-db
ADMIN_EMAIL=you@example.com ADMIN_PASSWORD='at-least-12-characters' make create-admin

# LLM providers/routes/prices (SPEC-004 R6):
cp config/llm.example.yaml config/llm.yaml   # git-ignored; fill in real model ids and prices
# for any provider with a key, set <PROVIDER_NAME>_API_KEY (e.g. OPENAI_API_KEY) in .env -
# seeding moves it into the secrets store and never writes it to the database or config/llm.yaml
make seed-llm                   # idempotent; refuses to seed a route with a <placeholder> model

# Knowledge map (SPEC-008): a synthetic e-commerce database with known rules and violations
make seed-store                 # generates (--seed 1 --scale small) and loads datapilot_store
```
Open http://localhost:3000 — you are redirected to `/login`; sign in with the admin credentials
above to reach the dashboard, which shows system status once `api`, `postgres` and `redis` are
healthy (SPEC-003).

## Ports
| Service | Port(s) |
| --- | --- |
| web | 3000 |
| api | 8000 |
| mcp | 8001 |
| postgres (platform) | 5432 |
| redis | 6379 |
| minio | 9000 (API), 9001 (console) |
| sample-db | 5433 (maps to container's 5432) |
| practice-db | 5434 (maps to container's 5432; practice-run scratch databases, ADR-007) |
| mailpit | 1025 (SMTP), 8025 (web UI) |

`worker` has no exposed port; its health is checked via a heartbeat file inside the container.

## Observability (SPEC-014)
The `observability` Compose profile is off by default; start it alongside the base stack with:
```bash
make up-observability           # otel-collector, Tempo, Prometheus, Loki, Alloy, Grafana
```
Set `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318` (and, per process,
`OTEL_SERVICE_NAME=datapilot-api`/`datapilot-worker`/`datapilot-mcp`) in `.env` before `make up`,
then restart the base stack (`make down && make up`) so `api`/`worker`/`mcp` actually export to it
-- the profile alone only starts the collector and the stores, it doesn't change what the
application processes export to. With `OTEL_EXPORTER_OTLP_ENDPOINT` unset, every process still
runs normally with no export attempted (R6).

| Service | Port(s) |
| --- | --- |
| grafana | 3001 (anonymous viewer access by default; see `deploy/docker-compose.yml`) |
| prometheus | 9090 |
| tempo | 3200 (query), 4317 (OTLP/gRPC ingest) |
| loki | 3100 |
| otel-collector | 4318 (OTLP/HTTP ingest) |

Open http://localhost:3001 and the **Datapilot AI** folder has the four provisioned dashboards
(see [docs/architecture/observability.md](../architecture/observability.md)). `/v1/system/status`
and Settings → System also link to Grafana once `GRAFANA_URL` is set in `.env`
(`http://localhost:3001` locally).

`make down-observability` stops just the observability profile's containers.

## Checking email notifications (SPEC-010)
A `notify` step with `channel: email` and no stored channel uses the default SMTP settings
(`SMTP_HOST`/`SMTP_PORT`, in Compose Mailpit's `1025`), so nothing needs to be configured to test
it locally. Open Mailpit's web UI at http://localhost:8025 to see every message it caught, or hit
its API directly: `curl http://localhost:8025/api/v1/messages`. A retried `notify` step reuses the
same deterministic `Message-ID` (`<{idem_key}@datapilot.local>`), so Mailpit still only ever shows
one message for it.

## Analyzing a connection (SPEC-008)
There is no `/knowledge-map` page yet (R11 is not built); drive it through the API once a
connection to `datapilot_store` exists (`POST /v1/connections`, then `POST /v1/connections/{id}/test`):
```bash
curl -X POST http://localhost:8000/v1/connections/<id>/analyze \
  -H "Content-Type: application/json" -H "X-CSRF-Token: <token>" --cookie "dp_session=<...>" \
  -d '{"sample_policy": "masked_pii"}'
# -> 202 {"run_id": "run_..."}
curl http://localhost:8000/v1/runs/<run_id>                       # progress, steps, cost
curl http://localhost:8000/v1/connections/<id>/knowledge-map      # summary once it finishes
curl "http://localhost:8000/v1/knowledge-items?connection_id=<id>&kind=rule"
```

## Connecting an MCP client (SPEC-013)
There is no `/mcp` page yet (R10 is not built); create an endpoint through the API, then point an
MCP client at it. The token is shown **only** in the create response.
```bash
curl -X POST http://localhost:8000/v1/mcp-endpoints \
  -H "Content-Type: application/json" -H "X-CSRF-Token: <token>" --cookie "dp_session=<...>" \
  -d '{"connection_id": "conn_...", "name": "Local test", "tables": ["public.customer"]}'
# -> 201 {"id": "ep_...", "url": "http://localhost:8001/mcp/ep_...", "token": "dp_mcp_...", "tools": [...]}
```
Any MCP client that supports Streamable HTTP can connect with that `url` and an
`Authorization: Bearer <token>` header - a generic config block, as a template:
```json
{"mcpServers": {"datapilot": {"url": "http://localhost:8001/mcp/ep_...",
                               "headers": {"Authorization": "Bearer dp_mcp_..."}}}}
```
This is a template, not a guarantee: confirm the exact client configuration (this JSON shape, a
different one, or a CLI flag) in your specific client's current documentation - client
configuration shapes change independently of this runbook, and so does the official Python SDK's
own client construction API. Test a tool without any client at all through the admin API's
`POST /v1/mcp-endpoints/{id}/test-call`, which runs the same code path.

## Resetting the environment
```bash
make down                       # stop and remove containers
docker volume rm \
  deploy_postgres_data deploy_redis_data deploy_minio_data deploy_sample_db_data
rm -rf .cache                   # drop downloaded sample-database dumps
make up migrate bootstrap seed
```

## Troubleshooting
- **A service never reports healthy**: `make logs` and check that service's healthcheck
  command manually with `docker compose -f deploy/docker-compose.yml exec <service> <command>`.
- **`make seed` fails to download**: Pagila/Chinook are fetched from GitHub at seed time; check
  network access, then re-run `make seed` (already-downloaded files in `.cache/` are reused).
  Pagila is pinned to the `pagila-v3.0.0` tag, not `master`: Pagila 4.0+ requires Postgres 18
  (it uses the built-in `uuidv7()`), but `sample-db` runs Postgres 16.
- **`minio` image pull fails**: upstream `minio/minio` now requires a registry login; this repo
  uses `bitnamilegacy/minio` instead (see `deploy/docker-compose.yml`). Re-pin to a maintained
  image before any production use.
- **`/readyz` returns 503**: the body names which dependency (`postgres` or `redis`) is
  unreachable; check that service's logs and healthcheck.
- **A required environment variable is missing**: every process fails fast at startup naming the
  missing variable (see `core/common/settings.py`); check `.env` against `.env.example`.
- **Migrations**: `make migrate` is idempotent (`alembic upgrade head`); `uv run alembic
  downgrade base` reverses everything.
- **`make bootstrap` seems to do nothing on a second run**: that's correct — it only creates the
  default tenant/project if none exist yet (R7).
- **Secrets store errors at startup**: `SECRETS_MASTER_KEY` must be a real Fernet key (see
  above), not an arbitrary string; a `SecretsDecryptError` when reading a secret usually means
  the key in `.env` doesn't match the one the value was encrypted with (see
  [docs/architecture/secrets.md](../architecture/secrets.md)).
- **`make create-admin` refuses to run**: an admin already exists; pass `--reset-password` (e.g.
  `docker compose ... exec -T api python -m apps.api.cli create_admin --reset-password`) to change
  its password, or run it with no admin in the database yet. The password must be at least 12
  characters.
- **Signed in, but every page bounces back to `/login`**: the `(app)` layout validates the session
  by calling the api service; check `make logs api` — this also happens if `api`, `postgres` or
  `redis` is down, since the web app fails closed (see
  [docs/architecture/web-app.md](../architecture/web-app.md)).
- **`make seed-llm` fails naming a route**: a tier in `config/llm.yaml` still has a
  `<placeholder>` model id; fill it in from that provider's current model list (never copied from
  this repo's docs or code) and re-run (idempotent).
- **A provider shows `has_key: false` after `make seed-llm`**: the matching
  `<PROVIDER_NAME>_API_KEY` environment variable (e.g. `OPENAI_API_KEY`) wasn't set when seeding
  ran; set it and re-run `make seed-llm`, or set the key through the Settings → Models UI instead.
