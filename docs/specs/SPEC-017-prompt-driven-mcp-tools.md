---
status: approved
owner: core/channels
last_reviewed: 2026-12-03
purpose: Let a user describe an MCP server's tools in plain English (tables optional) and have the system generate, validate and let them review/edit the resulting MCP tools, reusing the existing SQL-safety validators unchanged.
---
# SPEC-017: Prompt-driven MCP tool generation

**Status:** approved
**Depends on:** SPEC-013 (MCP channel, implemented), SPEC-011 (builder and suggestions, implemented — this spec mirrors its LLM-generate/validate/repair pattern)
**Later change:** drafted write tools can have several statements and `DELETE`; see SPEC-022 R10.
**Modules touched:** `core/channels/mcp/` (new `synthesize.py`, new prompt file), `apps/api/routes/mcp_endpoints.py` (extended, not replaced), `apps/web` (MCP create wizard, endpoint detail page)

## Goal

Today, building an MCP endpoint means hand-picking tables (the system then auto-generates boilerplate `get_/list_/search_` tools per table) or hand-writing raw SQL for write tools. The user wants to instead describe what they want in a prompt ("give me a tool that finds overdue orders and one that marks an order shipped"), with table selection becoming optional — the system should figure out which tables are relevant on its own when none are given. This spec adds that generation path without touching how tools actually run (SPEC-013's read/write call paths, rate limiting, auth are untouched) and without weakening any existing guardrail: every generated tool's SQL goes through the exact same `validate_sql`/`validate_write` every hand-written tool already goes through.

## Behavior

In the MCP endpoint create wizard, table selection gets Select All/Deselect All and becomes optional. A new "Describe what you want" prompt field lets the user type a plain-English request. Submitting it calls a new **draft** endpoint (no database write yet): the system loads the connection's schema (and its knowledge map, if the connection has been analyzed — degrading gracefully to raw schema introspection otherwise, exactly like today's per-table generator already does), asks the LLM for the tools (reusing the structured-output JSON Schema + repair-loop pattern from `core/builder`'s `build_generate`/`build_repair`), and for each candidate: picks its kind (read/write), validates its SQL with `validate_sql`/`validate_write` exactly as today's hand-written-write-tool path does, excludes PII/secret-named columns exactly as the existing generator does, and normalizes its `params_schema` with the existing normalizer. A tool that can't be made to validate within the repair budget is reported back as failed with the reason — never silently dropped or weakened. The user reviews the drafted tools (editable name/description, read-only or editable SQL, per-tool include/exclude), optionally tweaks them, then creates the endpoint through the **existing, unchanged** create call — the draft step produces nothing the current `POST /v1/mcp-endpoints` can't already accept once that endpoint is extended to accept AI-drafted **read** tools too (today it only accepts user-supplied **write** tools; auto-generated read tools come only from the per-table templates). The endpoint's declared `tables` scope — the existing hard boundary every tool must stay inside — is auto-filled from whichever tables the draft actually used, so a user who gave zero tables still ends up with a correctly-scoped endpoint; a user who did pick tables keeps the LLM scoped to exactly those.

On an existing endpoint's detail page, "Edit with prompt" repeats the same draft call (passing the existing endpoint so the LLM sees its current tools as context, e.g. "also add a tool that cancels an order") and applies the result through an extended `PATCH` that can add or replace tool specs (not just toggle/rename, as it can today) — still re-validated the same way, and still unable to touch tables outside the endpoint's existing scope. A manual "Edit SQL" action on a single tool goes through the same validate-on-save path. The endpoint detail page also gets a plain "Copy as JSON" / "Download JSON" action exporting the endpoint's metadata and full tool list (never the one-time bearer token, which this spec does not change the handling of).

## Requirements

**R1 Draft generation.** `POST /v1/mcp-endpoints/draft-tools`, body `{connection_id, tables?: string[], prompt: string, existing_endpoint_id?: string}`. No database write. Loads schema via the existing `get_latest_schema_snapshot`/`create_schema_snapshot` path and knowledge map via the existing `_load_knowledge_map` (both already handle the "never analyzed" case). If `existing_endpoint_id` is given, its current tools are included as context and its `tables` scope is used as the ceiling candidate tables must stay within. Calls the LLM for structured output (JSON Schema response, not a bespoke text format) describing candidate tools (name, description, kind, sql, params_schema, columns, write_policy) plus which tables it used.

**R2 Validation and repair, no bypass.** Every candidate's SQL is validated with the existing `validate_sql` (read) or `validate_write` (write) from `core/db_gateway/validator.py` — the same functions and same call shape the hand-written-write-tool path already uses, `allowed_tables`/`writable_tables` restricted to the candidate's own declared tables intersected with the connection's real schema (never trusting the LLM's table claim blindly). On a `SqlRejected`, a repair prompt embeds its `.code`/`.message` and retries, bounded by the existing `BUILDER_MAX_REPAIRS` setting (no new config key). A tool still failing after repairs is returned in a `failed` list with the reason, not included in `tools`, and not silently dropped from the response.

**R3 Column/PII handling, reused.** Output columns for any table a generated tool reads go through the existing `generator.output_columns_for` (PII/secret exclusion, knowledge-map-aware with the same graceful no-knowledge-map fallback) — not reimplemented.

**R4 Create endpoint accepts drafted read tools.** `POST /v1/mcp-endpoints`'s `tools` input is extended to accept `kind: "read"` entries (today only `write` is accepted from the client; read tools only ever came from per-table templates) — validated via `validate_sql` the same way write entries already go through `validate_write`. The per-table template generation (R2/R3 of SPEC-013) is unchanged and still runs for any selected `tables`; drafted tools are additive to whatever templates the selected tables produce.

**R5 Edit an existing endpoint.** `PATCH /v1/mcp-endpoints/{id}` gains an optional `tools: ToolIn[]` field (alongside its existing `enabled`/`rate_limit_per_min`/`tool_descriptions`/`tool_enabled`, all unchanged): each entry is validated exactly as in R2/R4, then either replaces an existing same-named tool or appends a new one. A tool naming a table outside the endpoint's existing `tables` scope is rejected (`table_not_allowed`), not silently granted — broadening an endpoint's table scope itself is out of scope for this spec (see below). The validate-then-construct logic currently inlined only in the create route is factored into one shared function both routes call, so POST and PATCH never diverge in what they accept.

**R6 Wizard UI.** Select All/Deselect All on the tables step; the step itself becomes skippable. A prompt textarea step. A review screen after drafting: each tool shown with its description (editable), SQL (visible; editable before creation), a kind badge, and an include/exclude toggle; failed drafts shown with their reason. Creating proceeds through the existing create call per R4.

**R7 Edit-with-prompt and manual SQL edit in the UI.** Endpoint detail page: an "Edit with prompt" action calling R1 with `existing_endpoint_id` set, reviewed the same way as R6, applied via R5. A per-tool "Edit SQL" action that validates on save via the same R5 path (manual edits and prompt-driven edits share one backend path, never two).

**R8 Export.** Endpoint detail page: "Copy as JSON" (clipboard) and "Download JSON" (file) of `{id, name, url, rate_limit_per_min, tools}` (the same shape `GET /v1/mcp-endpoints/{id}` already returns, minus nothing sensitive since it never includes the token). No new endpoint needed — this reads data already available client-side.

**R9 Delete an existing tool, and a meaningful response for anything else.** A request can ask to remove an existing tool (e.g. "remove the list_categories tool"), not just add or edit one. Each drafted candidate carries an `action: "add"|"update"|"delete"`; a `"delete"` candidate needs only `name` and is checked against `existing_endpoint_id`'s current tools (never against a not-yet-created endpoint, which has no tools to delete) rather than going through SQL validation at all. A `"delete"` naming a tool that doesn't exist is reported in `failed`, not silently ignored and not treated as success. Confirmed deletions are returned as `deletions: string[]`; applying them goes through `PATCH /v1/mcp-endpoints/{id}`'s new `remove_tools` field (distinct from `tool_enabled`, which only disables a tool without removing it). The response also always carries `message: string` — the model's own plain-English note, used whenever a request can't be (fully) satisfied: out of scope (anything that isn't this endpoint's own tool list — its rate limit, enabled state, the connection, etc.), ambiguous, or naming a tool that doesn't exist — so the caller gets a specific reason instead of the generic "the model did not return any candidate tools" fallback.

## Contracts

- **API:**
  - New: `POST /v1/mcp-endpoints/draft-tools` → `{tools: ToolOut[], tables_used: string[], failed: [{intent: string, error: string}], deletions: string[], message: string}`. No side effects, no audit row (nothing is created).
  - Changed: `POST /v1/mcp-endpoints`'s `tools` (`ToolIn[]`) accepts `kind?: "read"|"write"` (default `"write"` for backward compatibility with every existing caller/test that omits it).
  - Changed: `PATCH /v1/mcp-endpoints/{id}` gains optional `tools: ToolIn[]` and optional `remove_tools: string[]`.
  - `docs/api/endpoints/mcp.md` updated for all four.
- **Data:** none. No migration — tools stay inside `channel_endpoints.scope` exactly as today.
- **Prompts:** new versioned prompt file(s) under `core/channels/mcp/prompts/` (e.g. `synthesize_tools.v1.md`, `synthesize_tools_repair.v1.md`), following this repo's "prompts are versioned files, never inline strings" rule — mirroring `core/builder`'s existing prompt files.

## Acceptance criteria

1. Given a connection and a prompt with zero tables selected, when drafted, then `tables_used` is non-empty and every returned tool's SQL passes `validate_sql`/`validate_write` with `allowed_tables` restricted to real tables of that connection.
2. Given a prompt that would require touching a table outside a user-supplied `tables` list, when drafted, then the resulting tool is either confined to the given tables or reported in `failed` — never silently expanded beyond them.
3. Given a candidate whose SQL fails validation, when drafted, then a repair attempt is made (up to the existing repair budget) before it is reported failed.
4. Given a successful draft, when the user creates the endpoint with the reviewed tools (some read, some write) and the auto-filled `tables`, then `POST /v1/mcp-endpoints` accepts it and the created endpoint's read tools work through the real MCP read call path exactly like a template-generated read tool.
5. Given an existing endpoint, when "Edit with prompt" drafts a tool for a table outside that endpoint's `tables`, then applying it via `PATCH` is rejected with `table_not_allowed`.
6. Given the endpoint detail page, when "Download JSON" is clicked, then the downloaded file contains the endpoint's tools and never a bearer token.
7. Given an existing endpoint and a prompt naming one of its current tools for removal, when drafted, then that name appears in `deletions`, and applying it via `PATCH`'s `remove_tools` actually removes it from the endpoint's tool list.
8. Given an existing endpoint and a prompt naming a tool that is not actually on it for removal, when drafted, then nothing is added to `deletions`, the attempt is reported in `failed`, and `remove_tools` is never called with a name that isn't really there.
9. Given a prompt describing something outside this endpoint's tool list (e.g. changing its rate limit) or too ambiguous to act on, when drafted, then `tools` and `deletions` are both empty and `message` contains the model's specific reason, not the generic fallback.

## Out of scope

- Broadening an existing endpoint's declared `tables` scope via prompt or PATCH (a deliberate security boundary this spec does not loosen — scope changes still require the full create-a-new-endpoint path, or a future, separately-reviewed spec).
- Any change to how a tool actually executes at call time (SPEC-013's read/write call paths, rate limiting, abuse detection are untouched).
- Multi-turn conversational refinement (each draft/edit call is a single prompt in, tools out — no chat history).
- Any backend change to token handling.

## Test plan

Unit tests for the new `synthesize.py`: a fake LLM provider (reused from `tests/unit` conventions) returning both valid and intentionally-invalid candidate SQL, asserting the repair loop fires and bounds correctly, and that a table outside scope is rejected rather than expanding scope. Integration test: draft → review → create end-to-end against a real sample database (Northwind/Pagila), asserting the created endpoint's read tool actually returns rows through the real MCP call path. Frontend: Vitest for the wizard's select-all/deselect-all, the review screen's include/exclude, and JSON export producing no token field.

## Docs to update

`docs/api/endpoints/mcp.md`, `docs/architecture/mcp.md` (note the draft path doesn't touch the runtime call paths it documents).
