.PHONY: help up down logs seed seed-large seed-store migrate bootstrap seed-llm openapi client \
	create-admin fmt lint types test test-unit test-int test-chaos test-perf test-smoke docs-check \
	check schemas docs-nodes up-observability down-observability reconcile-costs eval eval-ws7

COMPOSE := docker compose --env-file .env -f deploy/docker-compose.yml

help: ## list available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

up: ## start the full v1 stack
	$(COMPOSE) up -d --build

down: ## stop the stack and remove containers
	$(COMPOSE) down

up-observability: ## SPEC-014 R5: start the observability profile (otel-collector, Tempo, Prometheus, Loki, Alloy, Grafana)
	$(COMPOSE) --profile observability up -d --build

down-observability: ## stop and remove the observability profile's containers
	$(COMPOSE) --profile observability down

logs: ## tail logs for every service
	$(COMPOSE) logs -f

seed: ## load Pagila and Chinook into sample-db with dp_reader/dp_writer roles
	uv run python -m tools.seed.load

seed-large: ## additionally load the 3-month airlines demo
	uv run python -m tools.seed.load --large

seed-store: ## generate and load the Datapilot Store (SPEC-008 R12) into sample-db
	uv run python -m tools.datapilot_store.generate --scale small --load

migrate: ## run Alembic migrations against the running platform Postgres
	$(COMPOSE) exec -T api alembic upgrade head

bootstrap: ## create the default tenant and project if none exist (idempotent)
	$(COMPOSE) exec -T api python -m core.common.bootstrap

create-admin: ## create (or --reset-password) the single admin user from ADMIN_EMAIL/ADMIN_PASSWORD
	$(COMPOSE) exec -T api python -m apps.api.cli create_admin

seed-llm: ## load config/llm.yaml into llm_providers/model_routes (idempotent; see config/llm.example.yaml)
	$(COMPOSE) exec -T api python -m core.llm_gateway.seed

openapi: ## regenerate docs/api/openapi.yaml from the FastAPI app
	uv run python -c "from pathlib import Path; from tools.docs_check._openapi import generate_spec, write_spec; write_spec(Path('docs/api/openapi.yaml'), generate_spec())"

client: ## regenerate the typed web API client from docs/api/openapi.yaml
	cd apps/web && pnpm run generate-client

fmt: ## format Python and web code
	uv run ruff format .
	cd apps/web && pnpm run format

lint: ## lint Python and web code, and enforce module boundaries
	uv run ruff check .
	uv run lint-imports
	cd apps/web && pnpm run lint

types: ## type-check Python (mypy --strict) and web (tsc --noEmit)
	uv run mypy
	cd apps/web && pnpm run typecheck

test: test-unit test-int ## run the full test suite

test-unit: ## unit tests only
	uv run pytest tests/unit tools/docs_check/tests -q

test-int: ## integration tests only (spins up Postgres/Redis via testcontainers)
	uv run pytest tests/integration -q

test-chaos: ## SPEC-007 R17/AC17: kill real worker processes at random and assert zero data loss (nightly job)
	uv run pytest tests/chaos -q -s

test-perf: ## SPEC-007 R17/AC18: engine-overhead-per-step p95 (nightly job; CI asserts a looser bound)
	uv run pytest tests/perf -q -s

test-smoke: ## SPEC-014 R5/AC11: observability-profile smoke test against `make up-observability` (nightly job)
	uv run pytest tests/smoke -q -s

reconcile-costs: ## SPEC-014 R8: print ledger totals per provider/model for a period (--from/--to/--csv)
	uv run python -m tools.reconcile_costs

docs-check: ## verify every doc against the code (R13)
	uv run python -m tools.docs_check.cli

schemas: ## regenerate docs/workflow/workflow.schema.json from the workflow Pydantic models (SPEC-006 R9)
	uv run python -m tools.docs_gen.schema

docs-nodes: ## refresh the generated Config/Outputs tables in docs/workflow/nodes/<type>.md (SPEC-006 R11)
	uv run python -m tools.docs_gen.nodes

eval: ## SPEC-020 R9: reproduce baseline numbers for the dev databases (fake LLM provider, no spend)
	uv run python -m tools.kb_eval.run --db datapilot_store_small --llm-provider fake
	uv run python -m tools.kb_eval.run --db pagila --llm-provider fake
	# WS9 (does the better map give better tools?): see `make eval-ws7` below. It needs an
	# already-registered, already-analyzed connection id/tenant id (unlike the --db registry names
	# above), so it isn't wired into this target; it is its own, separately-documented target.

# WS9's reproduction command for the WS7 3-arm tool-generation ablation (knowledge map -> generated
# tools -> task success / invalid-write rate), the central end-to-end claim in
# docs/research/RESEARCH_PLAN.md section 4 (WS9) and docs/research/handoff/WS7.md.
# Defaults point at the already-analyzed Datapilot Store connection this ablation was run against
# (see docs/research/handoff/WS7.md section 1). Override CONNECTION_ID/TENANT_ID for a different
# connection (e.g. after `make seed-store` + analyzing it, which mints new ids each time).
CONNECTION_ID ?= conn_01M95ZJPWQBX2FTHKJJ1FH45A5
TENANT_ID ?= ten_01M8SJ83CF8FBXCJ7DY6TAVY9P
LLM_PROVIDER ?= fake
# Default LLM_PROVIDER=fake is a free pipeline check only - it will NOT reproduce the real $
# task-success numbers in docs/research/handoff/WS7.md, since a fake model's tool choice is not
# the real model's. To reproduce those numbers (costs ~$0.005-0.03, see the handoff note), run:
#   make eval-ws7 LLM_PROVIDER=real CONFIRM=1
eval-ws7: ## WS9/WS7: 3-arm tool-generation ablation (fake provider = free pipeline check; see comment above for the real-$ reproduction)
	uv run python -m tools.kb_eval.ws7_tool_ablation \
		--connection-id $(CONNECTION_ID) --tenant-id $(TENANT_ID) \
		--llm-provider $(LLM_PROVIDER) $(if $(filter 1,$(CONFIRM)),--confirm,)

check: lint types test docs-check ## everything CI runs
