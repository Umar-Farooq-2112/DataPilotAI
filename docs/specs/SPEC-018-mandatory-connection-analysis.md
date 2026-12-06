---
status: approved
owner: core/analyzer
last_reviewed: 2026-12-06
purpose: Make a connection's analysis mandatory (settings/env-controlled) before building MCP tools on it, so prompt-driven generation always has real column meanings, PII flags and mined business rules to work from instead of blind schema introspection - and persist one detailed, human-readable summary so nothing downstream ever re-touches customer data to get it.
---
# SPEC-018: Mandatory connection analysis

**Status:** approved
**Depends on:** SPEC-005 (connections, implemented), SPEC-008 (knowledge map, implemented), SPEC-013/SPEC-017 (MCP channel + prompt-driven tools, implemented)
**Modules touched:** `core/common/settings.py` (done), `core/analyzer/status.py` (done - shared by both tracks below), `core/analyzer/persist.py`, `apps/api/routes/connections.py`, `apps/api/routes/knowledge_map.py`, `apps/api/routes/mcp_endpoints.py`, `apps/web`, `migrations/`

## Goal

Today, analysis is a manual, easy-to-skip button. SPEC-017's prompt-driven MCP tool generation already never re-reads live customer data at tool-build time (it reads a cached schema snapshot plus, when present, the knowledge map) - but "when present" is the gap: a user can build an MCP endpoint having never analyzed the connection at all, so the LLM drafts tools blind to column meaning, PII, and mined business rules. This spec closes that gap with a settings-controlled gate, not a hardcoded one, and adds one consolidated, persisted, human-readable analysis summary.

## Behavior

When `REQUIRE_CONNECTION_ANALYSIS=true` (default): the moment a connection's test succeeds for the first time, an analysis run is kicked off automatically - no button needed. Building or editing MCP tools (by table selection or by prompt) is blocked with a clear, specific error until that connection has at least one `succeeded` analysis run; re-testing an already-analyzed connection never re-triggers analysis. When the flag is `false`, everything behaves exactly as before this spec (manual, optional analysis) - this is an operator-facing toggle (e.g. for a demo on a connection nobody wants to wait on), not a per-tenant or per-connection setting.

## Requirements

**R1 Settings flag.** `require_connection_analysis: bool = True` in `Settings`, env `REQUIRE_CONNECTION_ANALYSIS` (done - `core/common/settings.py`).

**R2 Shared status check.** `core/analyzer/status.py`'s `latest_analysis_status(session, connection_id) -> str | None` (done): the status of the most recent `kind="analysis", subject_type="connection"` run, or `None` if one has never run. Both R3 and R4 use this and only this - no second notion of "analyzed" is invented.

**R3 Auto-trigger (Track A).** In `apps/api/routes/connections.py`'s `test_connection_route`: when the test's resulting `status` is `"ready"` **and** `settings.require_connection_analysis` is true **and** `latest_analysis_status(...)` is `None` (never analyzed - not "currently running", not "failed before", just never attempted), start an analysis run exactly the way `apps/api/routes/knowledge_map.py`'s existing `analyze_connection_route` already does (same `engine_service.start_run(kind="analysis", definition=build_analysis_workflow(), ...)` call, same audit action `connection.analyze`, actor `system:auto_analyze`) - reuse that path, don't duplicate it (factor the body of `analyze_connection_route` into a small shared function both routes call if that's cleaner than copy-pasting). A test that comes back `failed` never triggers analysis (there's nothing to analyze yet).

**R4 Persisted, detailed summary (Track A).** `core/analyzer/persist.py`'s `kb_persist` node gains one more step after it writes `knowledge_items`: render one markdown document from everything just persisted (table meanings with their `role`/`grain`, column meanings with `semantic_type`/`pii`, relationships with confidence, every confirmed-shape rule with its plain-English explanation, trend highlights) and store it on the `schema_snapshots` row (`summary_markdown: text, nullable`, migration). This never re-queries customer data - it is built entirely from the `knowledge_items`/stats this same run already computed. Exposed as `summary_markdown: str | None` on `GET /v1/connections/{id}/knowledge-map`'s `KnowledgeMapSummaryOut`.

**R5 Creation gate (Track B).** `POST /v1/mcp-endpoints` and `POST /v1/mcp-endpoints/draft-tools`: when `settings.require_connection_analysis` is true, call `latest_analysis_status` for the request's `connection_id`; if it is not `"succeeded"`, reject with `422` and a code that distinguishes the two real cases a user needs different advice for: `analysis_required` (status is `None` or `"failed"`/`"cancelled"` - nothing to wait for, something needs to be (re)started) vs. `analysis_in_progress` (status is `"queued"`/`"running"`/`"waiting_approval"` - just wait). `PATCH /v1/mcp-endpoints/{id}` (editing an *existing* endpoint's tools) is **not** gated - broadening scope away from a shipped, working endpoint over one missed analysis is a worse failure mode than letting an edit through; this spec only gates *new* tool generation.

**R6 UI (Track B).** The MCP endpoint create wizard and the "Edit with prompt"/"Edit with AI" panel surface `analysis_required`/`analysis_in_progress` as a specific, actionable message (not a generic error toast) - "This connection hasn't been analyzed yet" with a one-click "Analyze now" action reusing the existing manual-analyze call, or "Analysis is running - this will be ready shortly" with no action needed. The connection detail page's existing analysis UI gains the `summary_markdown` panel (R4) and needs no change to its manual "Analyze" trigger (it still works exactly as today; R3 just means a user usually never has to click it).

## Contracts

- **API:** `POST /v1/connections/{id}/test` unchanged request/response shape, new side effect only. `GET /v1/connections/{id}/knowledge-map` response gains `summary_markdown: string | null`. `POST /v1/mcp-endpoints` and `POST /v1/mcp-endpoints/draft-tools` gain possible `422` responses with code `analysis_required` or `analysis_in_progress`. `docs/api/endpoints/connections.md`, `docs/api/endpoints/knowledge-map.md` (if it exists; else the relevant section of whichever doc covers it), `docs/api/endpoints/mcp.md` updated.
- **Data:** migration adding `schema_snapshots.summary_markdown text, nullable`. No other schema change (R2/R5 read the existing `runs` table).
- **Settings:** `REQUIRE_CONNECTION_ANALYSIS` (done).

## Acceptance criteria

1. Given `REQUIRE_CONNECTION_ANALYSIS=true` and a connection that has never been analyzed, when its test succeeds, then an analysis run starts automatically without any further user action.
2. Given that same connection, when it is re-tested a second time (test already `ready` once before), then no second analysis run is started.
3. Given `REQUIRE_CONNECTION_ANALYSIS=true` and a connection with no successful analysis run, when `POST /v1/mcp-endpoints` or `.../draft-tools` is called for it, then it is rejected `422 analysis_required` (or `analysis_in_progress` if one is currently running) and nothing is created.
4. Given that same connection once its analysis run reaches `succeeded`, when the same call is retried, then it proceeds normally.
5. Given `REQUIRE_CONNECTION_ANALYSIS=false`, then auto-trigger never fires and the creation gate never blocks - behavior is identical to before this spec.
6. Given a completed analysis, when `GET /v1/connections/{id}/knowledge-map` is called, then `summary_markdown` is a non-empty, human-readable document built only from already-persisted `knowledge_items` (verifiable by asserting it never triggers a new DB-gateway query against the customer connection).
7. Given the MCP creation wizard or "Edit with AI" on a not-yet-analyzed connection, then the UI shows the specific `analysis_required`/`analysis_in_progress` message, not a generic error.
8. Given an existing MCP endpoint and a prompt-driven `PATCH` edit to its tools (SPEC-017's "Edit with prompt"), then it is unaffected by this spec's gate regardless of analysis status (R5).

## Out of scope

Per-tenant or per-connection override of the flag (it is one operator-wide setting). Blocking workflow/agent building on un-analyzed connections (explicitly deferred - this spec only gates MCP tool creation, per the user's immediate ask; agents are a future version per `docs/product/scope-v1.md`). Re-running analysis automatically when the underlying schema changes (that remains a manual re-analyze, unchanged by this spec). A richer multi-document summary format (one markdown document is enough for v1).

## Test plan

Unit: `latest_analysis_status` (already covered implicitly by existing knowledge-map tests' pattern; add direct coverage), the auto-trigger decision logic (never-analyzed vs. already-analyzed vs. flag off), the gate's two distinct error codes, `kb_persist`'s markdown rendering (given a fixed set of `knowledge_items`, assert exact expected sections appear, and that it makes no DB-gateway call). Integration: a connection test → auto-analysis → MCP creation now allowed, end to end. Frontend: Vitest for the wizard's blocked state and its "Analyze now" action.

## Docs to update

`docs/api/endpoints/connections.md` (or wherever `POST .../test`'s side effects are documented), the knowledge-map summary endpoint's doc, `docs/api/endpoints/mcp.md` (new 422 codes on the two routes), `docs/knowledge-map/analysis.md` (mention the persisted summary), `docs/architecture/data-model.md` (new column), this spec (`implemented`, links).

## Open questions

None.
