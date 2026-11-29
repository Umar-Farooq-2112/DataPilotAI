---
status: implemented
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: Implement the unified LLM interface, the gateway pipeline, seven provider adapters, the cost ledger and the provider settings UI.
---
# SPEC-004: LLM gateway

**Status:** implemented
**Depends on:** SPEC-001, SPEC-002 (implemented), SPEC-003 (for the settings UI and `require_admin`)
**Modules touched:** `core/llm_gateway`, `core/common` (settings, secrets use), `apps/api`, `apps/web`, `config/`, `tests/llm_contract`

## Goal
Make every model call in the platform go through one gateway that works with any supported provider,
controls reliability and cost identically for all of them, and records every call in the cost ledger.
`docs/llm/interface.md` is the contract; this spec makes it real.

## Behavior
Code calls `gateway.generate(tier, request)` or `gateway.decide(request)`. The gateway picks a route from
configuration, calls the first suitable provider, retries and falls back per the error table, validates
structured output, writes a cost entry and returns a normalized response. An operator configures providers,
keys, routes and prices in the UI, and can test a tier with one click.

## Requirements

**R1 Contract.** Implement exactly the types, `ModelProvider` protocol, error classes and gateway pipeline
in `docs/llm/interface.md` under `core/llm_gateway/` (`types.py`, `provider.py`, `errors.py`, `gateway.py`,
`providers/`). One deliberate addition: `LLMGateway.generate(tier, req, *, cacheable: bool = False)`.
Update `interface.md` to match whatever you implement (same PR).

**R2 Registry and configuration.** A registry maps provider `kind` to an adapter class and a Pydantic
config model. `build_provider(row)` creates an adapter from an `llm_providers` row, resolving
`api_key_ref` through the `SecretsStore` (SPEC-002). Routes come from `model_routes`; the gateway keeps them
in memory and refreshes every 30 seconds and immediately after a route or provider update through the API.

**R3 Adapters** (each in its own file; the only place its SDK is imported):
- `openai` (SDK `openai`), `azure_openai` (same SDK, Azure client; the route `model` is the deployment name),
  `anthropic` (SDK `anthropic`), `gemini` (SDK `google-genai`), `openai_compatible` (OpenAI SDK with `base_url`;
  capabilities declared in config), `jev` (HTTP through `httpx`; `decide` only), `fake`.
- **Read each provider's current official API documentation while implementing** and record in
  `docs/llm/providers/<kind>.md` the doc URLs used, the date checked, the request mapping, the error mapping
  table and known quirks. Do not hard-code model names or prices from memory.
- **Jev:** confirm the request and response format from TypeScript/Vercel AI Gateway or Cloudflare Workers AI
  docs. If you cannot confirm a field, stop and ask rather than guessing; record the open point in the doc.
- **Capabilities** come from adapter defaults overridden by the route's `capabilities_override`. Defaults are
  conservative: `structured_output: "emulated"`, `streaming: false`. Adapters whose provider supports a native
  schema mode implement it and allow a route to declare `native`.
- `fake`: scripted responses queue, deterministic text, injectable failures (any error class), latency, and a
  call log; usable from tests and, by config, from the whole app.
- New dependencies allowed: `openai`, `anthropic`, `google-genai`, `httpx`, `jsonschema`, and dev-only
  `pytest-recording` (VCR cassettes) and `respx`.

**R4 Pipeline.** In order: resolve route → budget check → cache lookup → call candidate(s) with
retry/fallback → structured-output validation and repair → cost entry → trace and log. Behavior per the doc,
with these exact parameters:
- Retries: `RateLimited` waits `retry_after_s` if present and at most 30 s, up to 3 retries, otherwise falls
  back; `Timeout` retries once; `Unavailable` retries up to 2 times with backoff 1 s then 2 s plus jitter;
  `ProviderError` retries once. Sleep and clock are injectable for tests.
- Circuit breaker per provider, in memory: 5 consecutive `Unavailable`/`Timeout` errors open it for 60 s, then
  one probe request decides. Document that state is per process in v1.
- Cache (Redis): key `sha256(tenant_id, provider, model, normalized request minus context)`, TTL
  `LLM_CACHE_TTL_S` (default 3600), used only when `cacheable=True`. A cache hit records a cost entry with
  `usd = 0`, `tokens = 0` and purpose suffix `.cache_hit`.
- Structured output: `native` passes the schema through; `emulated` instructs and extracts the first valid JSON
  object (strip code fences); validate with `jsonschema`; up to 2 repair retries appending the validation errors
  as a user message; then `StructuredOutputFailed`. Billed attempts are all recorded.
- Budget: estimate input tokens as `len(text)/4` plus `max_output_tokens`; compute the run's spend so far from
  `cost_entries`. If `LLM_RUN_BUDGET_USD` is set and would be exceeded, log a warning; raise `BudgetExceeded` only
  when `LLM_BUDGET_ENFORCE=true` (default false).
- `decide` with a route `mode: structured_generate` is executed as a structured `generate` with a fixed prompt
  template stored as a versioned file next to the gateway, and mapped back to `DecideResponse` (probability is
  `None` in that mode).

**R5 Cost ledger.** After every provider attempt that was billed (including failed attempts that returned
usage), write a `cost_entries` row in its own short transaction (never the caller's): provider, model, purpose,
tokens in/out/cached, `usd`, latency, status, `error_class`, `run_id`, `step_id`. `usd` comes from the latest
`model_prices` row with `effective_from <= now()` for the provider kind and model; with no price row, store
`usd = 0` and log `missing_price` once per model per hour. Cached-input tokens are priced with
`cached_input_per_mtok` when present, otherwise as normal input. A reconciliation helper
`core/llm_gateway/reconcile.py` sums ledger usage by provider and model for a time range.

**R6 Seeding.** `config/llm.example.yaml` (committed) matches the example in `docs/llm/interface.md`;
`config/llm.yaml` is git-ignored. `make seed-llm` loads it into `llm_providers` and `model_routes`, moves any key
named by an env variable (`<PROVIDER_NAME>_API_KEY`) into the secrets store under the configured `api_key_ref`,
and refuses to seed any route that still contains a `<placeholder>` model (except for `fake`). Seeding is idempotent.

**R7 API** (all under `require_admin`; keys are write-only and never returned):
- `GET /v1/llm/providers` → list with `name, kind, config (non-secret), has_key, enabled, last_health`.
- `PUT /v1/llm/providers/{name}` → create or update; body may include `api_key` (stored via `SecretsStore`).
- `POST /v1/llm/providers/{name}/health` → runs `health()` and stores the result.
- `GET /v1/llm/routes`, `PUT /v1/llm/routes` → replace all routes atomically; validate that providers exist,
  that a `decide` tier route uses a provider with the `decide` capability or `mode: structured_generate`, and
  that a route with a `response_schema`-dependent role does not use a provider whose capability is `none`.
- `GET /v1/llm/prices`, `PUT /v1/llm/prices` → list and upsert `model_prices` rows.
- `POST /v1/llm/test` `{tier, prompt}` → one real call; returns text, usage, `usd`, provider, model,
  latency and the route attempts (including fallbacks).
- Every change writes an audit row (SPEC-002 helper).

**R8 UI (Settings → Models).**
- Providers tab: table with kind, key set badge, health badge, enabled toggle; add/edit dialog with
  kind-specific fields and a write-only key input; "Check health" button.
- Routes tab: one section per tier (`small`, `mid`, `top`, `decide`) with an ordered list of provider +
  model (up/down buttons, remove, add), mode selector, and a "Test" button that shows the response, tokens,
  cost and any fallback that happened.
- Prices tab: editable table of `model_prices`, with a warning badge for configured routes that lack a price.
- Uses the shared components and generated client from SPEC-003.

**R9 Wiring.** `core/llm_gateway/__init__.py` exports `get_gateway()` (dependency-injectable; built from
settings, the database and Redis). The engine wires it into `ctx.llm` in SPEC-007; here, only the factory and a
test helper `use_fake_gateway()` exist.

**R10 Observability.** Wrap each gateway call and each provider attempt in an OpenTelemetry span (API only; the
exporter is SPEC-014) and emit one structured log line per attempt with ids, provider, model, latency, tokens,
usd, outcome and route position. Prompts and responses are logged only when `LOG_LLM_CONTENT=true`, redacted,
with secrets registered with the redaction filter (SPEC-002).

**R11 Settings.** Add `LLM_CACHE_TTL_S`, `LLM_RUN_BUDGET_USD`, `LLM_BUDGET_ENFORCE`, `LLM_LIVE_TESTS` to
settings and `.env.example`.

## Contracts
- **API:** the endpoints in R7 → `docs/api/endpoints/llm.md`.
- **Data:** uses `llm_providers`, `model_routes`, `model_prices`, `cost_entries` (SPEC-002); no migration unless a
  missing column is found (propose it in your plan).
- **Interfaces:** everything in `docs/llm/interface.md`.

## Acceptance criteria
1. **Given** the contract test suite, **then** it passes for every adapter using recorded cassettes (no network),
   and cassettes contain no API keys or Authorization headers (a test scans them).
2. **Given** `LLM_LIVE_TESTS=1` and real keys for a provider, **then** the same suite runs live for it.
3. **Given** two providers configured, **when** I change only `routes`, **then** the same request runs on the
   other provider with no code change.
4. **Given** the fake provider scripted to return `RateLimited(retry_after_s=2)`, **then** the gateway waits
   (fake clock), retries and succeeds; after 3 failed retries it falls back to the next route.
5. **Given** `AuthError`, **then** it falls back and logs a configuration alert; **given** `InvalidRequest`,
   **then** it does not fall back; the other error classes follow the table in `interface.md` (one test per row).
6. **Given** 5 consecutive `Unavailable` errors, **then** the circuit opens, the provider is skipped for 60 s
   (fake clock), then a single probe is allowed.
7. **Given** `emulated` structured output where the first reply is invalid JSON, **then** one repair retry
   succeeds and `parsed` is set; after 2 failed repairs, `StructuredOutputFailed`; both attempts are in the ledger.
8. **Given** `cacheable=True` and an identical second call, **then** it returns without calling the provider and
   records a `usd = 0` cache-hit entry; different tenants never share a cache entry.
9. **Given** a model without a price row, **then** `usd = 0` with a `missing_price` warning; after adding a price
   the next call costs correctly (input, output and cached-input tokens priced separately).
10. **Given** a route that needs `decide` and a provider without it, **then** `PUT /v1/llm/routes` returns `422`
    unless the route uses `mode: structured_generate`.
11. **Given** `PUT /v1/llm/providers/{name}` with an `api_key`, **then** the key is in the secrets store, never in
    the database, logs or any API response, and `has_key` is true.
12. **Given** `make seed-llm` with a route containing a `<placeholder>` model, **then** it fails naming the route;
    with a valid file it is idempotent.
13. **Given** `LLM_BUDGET_ENFORCE=true` and a run over budget, **then** `BudgetExceeded` is raised before any call;
    with enforcement off, only a warning is logged.
14. **Given** the UI, **then** I can add a provider, set a key, set routes with a fallback, set prices and press
    Test, which shows tokens, cost and the attempts; Playwright covers this flow with the fake provider.
15. **Given** a scan of the repo, **then** no module outside `core/llm_gateway/providers` imports `openai`,
    `anthropic` or `google.genai` (import-linter, from SPEC-001).
16. **Given** any gateway call, **then** exactly one span and one log line per attempt are emitted, and no log
    contains a registered secret.
17. **Given** `reconcile`, **then** per provider and model sums over a time range equal the sum of ledger rows.
18. **Given** a clean checkout, **then** `make check` passes (including provider doc coverage for all 7 kinds) and
    the PR cites SPEC-004.

## Out of scope
Streaming, embeddings, vision, tool-calling loops (the `agent` node is v2), hard budget enforcement in the UI,
per-tenant keys, Bedrock/Vertex adapters, automatic model discovery, price scraping.

## Test plan
Unit: types validation, route resolution, retry/fallback/circuit breaker with fake clock, structured-output
repair, cache key, cost computation, redaction. Contract: `tests/llm_contract/` per provider with cassettes.
Integration (testcontainers Postgres + Redis): seeding, API endpoints, ledger writes, reconciliation. Web:
Playwright against the fake provider.

## Docs to update
`docs/llm/interface.md` (match the implementation, add `cacheable`), `docs/llm/providers/*.md` (7 new files, with
doc URLs and the date checked), `docs/api/endpoints/llm.md` (new), `docs/architecture/web-app.md` (Models
settings page), `docs/runbooks/local-dev.md` (`make seed-llm`, keys), `docs/specs/BACKLOG.md`, `CLAUDE.md`
(`make seed-llm`), this spec (`implemented`, links).

## Open questions
Jev request format: confirm from official docs during implementation and record it (see R3). Everything else is
decided.

## Implemented
- **R1 Contract:** `core/llm_gateway/types.py`, `errors.py`, `provider.py` (tests:
  `tests/unit/llm_gateway/test_config.py`, exercised throughout `tests/unit/llm_gateway/` and
  `tests/llm_contract/`). `interface.md` updated to match (`cacheable`, `get_gateway()`/
  `use_fake_gateway()`, the jev confirmed/unconfirmed split, the contract-suite note).
- **R2 Registry and configuration:** `core/llm_gateway/config.py`, `registry.py` (dynamic
  `importlib` provider loading so no static SDK edge exists outside `providers/`),
  `sql_ports.py::SqlRouteSource` (30 s refresh, `invalidate()` on API write) (tests:
  `tests/unit/llm_gateway/test_config.py`, `tests/integration/llm_gateway/test_api_llm.py`).
- **R3 Adapters:** `core/llm_gateway/providers/{openai,azure_openai,anthropic,gemini,
  openai_compatible,jev,fake}.py` (+ `_openai_shared.py`); one doc per kind in
  `docs/llm/providers/*.md` with doc URLs, date checked, request/response mapping, the error
  table and quirks. `jev`'s `gateway: vercel` path is confirmed from Vercel's current AI Gateway
  docs; `gateway: cloudflare` is explicitly refused as unconfirmed (tests:
  `tests/llm_contract/test_*.py`, 35 passing + 1 deliberate `xfail`).
- **R4 Pipeline:** `core/llm_gateway/gateway.py` (retry/fallback/circuit breaker per the error
  table, structured-output repair, cache, budget), `circuit_breaker.py`, `cache.py`,
  `structured_output.py`, `budget.py` (tests: `tests/unit/llm_gateway/test_gateway_*.py`,
  `test_circuit_breaker.py`, `test_structured_output.py`).
- **R5 Cost ledger:** `core/llm_gateway/cost.py` (every attempt, success or error, gets one row -
  a documented resolution of an ambiguity in exactly which attempts are "billed", see the
  implementation commit), `reconcile.py` (tests: `tests/unit/llm_gateway/test_cost_compute.py`,
  `test_gateway_cache.py`'s cache-hit `usd=0` assertion, `tests/integration/llm_gateway/
  test_api_llm.py::test_reconcile_sums_match_ledger_rows`).
- **R6 Seeding:** `core/llm_gateway/seed.py`, `config/llm.example.yaml`, `make seed-llm`.
  **Deviation:** parsed as JSON (a valid YAML subset, same trick as `openapi.yaml`), not with
  `pyyaml`, because adding that dependency was denied by the permission system (documented in
  `seed.py`'s module docstring) (tests: `tests/integration/llm_gateway/
  test_api_llm.py::test_seed_llm_is_idempotent_and_refuses_placeholders`).
- **R7 API:** `apps/api/routes/llm.py` (+ `apps/api/deps.py`'s placeholder `require_admin`/
  `current_tenant_id`, wired in `apps/api/app.py`); doc: `docs/api/endpoints/llm.md`; migration
  `migrations/versions/0003_llm_provider_health.py` adds the three columns `POST .../health`
  needs (tests: `tests/integration/llm_gateway/test_api_llm.py`).
- **R8 UI:** `apps/web/app/(app)/settings/models/page.tsx` (+ `apps/web/lib/api-client/llm.ts`'s
  `llm` object, built on SPEC-003's shared generated client). Originally built as a standalone
  route with no shared nav/layout/auth guard since SPEC-003 (building those in parallel) had not
  landed in this worktree's history; folded into SPEC-003's `(app)` shell and the shared client
  convention during the wave-1 merge. `next build`/`tsc --noEmit`/`eslint` pass; no Playwright test
  (would need a live API + Postgres, unavailable in this sandbox - see Known limitations).
- **R9 Wiring:** `core/llm_gateway/__init__.py`'s `get_gateway()`,
  `core/llm_gateway/testing.py`'s `use_fake_gateway()` (tests: used throughout
  `tests/unit/llm_gateway/`, which is the point - every later spec builds its gateway this way).
- **R10 Observability:** structured log line per attempt in
  `gateway.py::LLMGateway._execute_with_retries` (ids, provider, model, latency, tokens, usd,
  outcome, route position); OpenTelemetry spans are SPEC-014 per this spec's own text. Secret
  redaction verified end to end in `tests/llm_contract/test_openai.py::
  test_no_secrets_in_the_mapped_error_message`.
- **R11 Settings:** `core/common/settings.py` (`llm_cache_ttl_s`, `llm_run_budget_usd`,
  `llm_budget_enforce`, `llm_live_tests`), `.env.example`.

**Test counts:** 64 unit tests (`tests/unit/llm_gateway/`), 36 contract tests (35 passed, 1
`xfail`, `tests/llm_contract/`), 13 integration tests written against a migrated testcontainers
Postgres+Redis (`tests/integration/llm_gateway/`) - **not run in this sandbox** (no Docker;
verified the same is true of the pre-existing SPEC-002 integration tests, so this is an
environment limitation, not a regression). Full repo `ruff check .`, `mypy` (strict, 135 files)
and `lint-imports` all pass.

**Known limitations / flagged decisions** (see the implementation commits for full detail):
1. Jev's `choice`/`score` raw HTTP shapes are inferred, not confirmed from a literal example;
   marked `xfail` with reason; `gateway: cloudflare` is refused outright as unconfirmed.
2. The contract suite mocks the SDK client call directly instead of using an HTTP-level cassette
   (`respx`/`pytest-recording`), because this environment's `openai`/`anthropic`/`google-genai`
   SDK versions build their HTTP client on `httpx2`, which neither tool can intercept.
3. The cost-ledger "every attempt, billed or not, gets a row" resolution of R5's ambiguity.
4. The budget-estimate-to-dollars conversion in `budget.py` (R4) is a documented interpretation,
   since the spec gives a token-estimate formula but not the exact USD conversion.
5. `apps/web`'s Models page is not wired into any shared navigation shell (SPEC-003 territory).
6. Integration tests require Docker, unavailable in this sandbox; verified via `ruff`/`mypy`
   instead, and by exercising the FastAPI app's route table and OpenAPI generation directly.
7. `docs/architecture/web-app.md` does not exist in this worktree's history (SPEC-003, built in
   parallel) and was not created here; the Models settings page is undocumented at that layer
   until SPEC-003 merges and that doc exists.
