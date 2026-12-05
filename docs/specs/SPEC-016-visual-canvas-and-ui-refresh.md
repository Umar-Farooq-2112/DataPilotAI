---
status: draft
owner: apps/web
last_reviewed: 2026-12-02
purpose: Replace the JSON-only workflow editor with a drag-and-drop visual canvas (React Flow), finish the Settings and Knowledge Map pages left as placeholders, and apply a premium visual theme across the web app.
---
# SPEC-016: Visual workflow canvas and UI refresh

**Status:** draft
**Depends on:** SPEC-003 (web app shell, implemented), SPEC-006 (workflow schema and nodes, implemented), SPEC-008 (knowledge map, implemented except R11), SPEC-011 (builder and suggestions, implemented except its Graph view)
**Modules touched:** `apps/web` only. No backend, database, or API contract changes — `GET /v1/nodes`, the validate endpoint and `workflow.schema.json` already carry everything the canvas needs.

## Goal

Agents are currently edited as raw JSON text (`apps/web/app/(app)/agents/[id]/page.tsx`'s `"json"` sub-tab) with a read-only plain-English step list alongside it; there is no visual graph editor. Two more pages (`/settings`, `/knowledge-map`) are still `PlaceholderPage` stubs referencing specs that are actually already implemented on the backend. The current UI uses Tailwind 4 CSS-variable theming with a working light/dark/system toggle, but a flat, generic visual style. This spec closes all three gaps in one pass since they share the same design-system work.

## Behavior

A user opens an agent's workflow in its own full-screen editor route (`/agents/{id}/canvas`, not a tab embedded inside the agent detail page's layout, chrome, and side content) — an n8n-style builder that fills the viewport: a persistent top bar (agent name, status, save/validation state, a link back to the agent detail page), a collapsible node palette down one side, the canvas filling the remaining space, and a node inspector that opens as a panel over the canvas when a node is selected rather than permanently splitting the layout. Nodes render as cards positioned on a pannable/zoomable surface, connected by edges with arrowheads, laid out automatically on load (`@dagrejs/dagre`, top-to-bottom). The user drags a node type from the palette onto the canvas, connects nodes by dragging from one handle to another, opens the inspector to edit a node's config via a generated form (from `GET /v1/nodes`'s JSON Schema), and sees the same live validation the JSON editor already has. The agent detail page's "workflow" tab keeps a JSON sub-tab (the escape hatch) and a "steps" plain-English list, plus a prominent link/button into the full canvas route; both the full-page canvas and the JSON tab edit the same `definition` object via the same save/draft/validate calls — switching between them never loses unsaved edits. Saving, drafts, and versioning behavior do not change.

The Knowledge Map page shows the already-built backend's table/column/relationship data (`core/analyzer`, `core/builder`) as an ER-style React Flow diagram: tables as nodes, declared relationships as solid edges, inferred ones dashed with a confidence label, per SPEC-008 R11's original (never-built) description. The Settings root page becomes a real index/landing page linking to System, Notifications, Models and Components (all already real), instead of a stub.

The visual theme is rebuilt (not incrementally tweaked) from a concrete, analyzed reference — a live, logged-into SaaS product (EpochsLab, an ML-agent workspace tool) the user screenshotted and walked through live: its projects dashboard (greeting header, filter pills with counts, cards with a colored icon badge, status pill, segmented/pill progress bar, icon+metadata row) and its project workspace (breadcrumb + inline-editable title + status pill + action buttons in the top bar; a compact left resource sidebar; a right panel with icon+title+subtitle header, a status pill, a segmented progress indicator, and a step list where each row is a checkmark-circle + label + right-aligned status word; shimmer-block loading skeletons). These concrete patterns (segmented progress bars, status-word-per-row step lists, filter pills with counts, a greeting dashboard header, shimmer skeletons) are built as new/replacement shared primitives and applied across Dashboard, Agents list, Settings, Knowledge Map, and the canvas — not just new color tokens. Still CSS variables for color (same tri-state light/dark/system machinery — `ThemeProvider`/`useTheme` are not touched), but primitives may gain new visual variants (e.g. a segmented `Progress` component, a pill-style filter control) beyond the previous pass's restyle-only scope.

## Requirements

**R1 Canvas dependency and data flow.** Add `@xyflow/react` (React Flow's current package name) and `@dagrejs/dagre` to `apps/web/package.json`. The canvas reads the same `definition.nodes`/`definition.edges` shape already defined in `workflow.schema.json` — no new wire format. Node positions are not persisted in the workflow definition (the schema has no `x`/`y` fields and this spec does not add any); dagre computes a fresh layout on every load, and in-session drag repositioning is canvas-local UI state only, lost on reload. This is a deliberate, documented limitation (see Out of scope).

**R2 Node palette.** A sidebar lists every node type from `GET /v1/nodes`, grouped by `category` (as already returned by that endpoint), each showing its `display_name` and an icon (one icon per category, not per node type — reuse `ui-ux-pro-max`'s icon set already available to this session). Dragging a palette entry onto the canvas adds a `NodeEntry` with a generated unique `id` (`^[a-z][a-z0-9_]{0,39}$`, e.g. `<type>_<n>`), that node type's default/empty `config`, and no edges.

**R3 Node card.** Each canvas node renders: `label` (or `type` if unset), `type`, and a one-line config summary reusing the existing `describeSteps()` logic's per-node-type summarization (`apps/web/app/(app)/agents/[id]/page.tsx`) so canvas and the existing plain-English list agree. Trigger nodes (`type: "schedule"|"manual"`) render visually distinct (no input handle, since `trigger` is a single `TriggerEntry`, not a graph node — see R7 on how the trigger is represented).

**R4 Edges and connections.** Dragging from one node's output handle to another's input handle adds an `EdgeEntry` (`from`, `to`). An edge with a `when` expression shows a small label on the edge; editing it opens a text input (same expression language the JSON editor already accepts — no new validation beyond what `validateWorkflow` already does). Deleting a node removes its incident edges. Deleting an edge is a direct canvas action (select + delete key, or a hover-revealed button).

**R5 Node inspector.** Selecting a node opens a side panel with a form generated from that node type's config JSON Schema (`nodeCatalog[type].config` in `workflow.schema.json`, resolved via the existing schema the "json" tab's validator already loads) using a minimal schema-to-form renderer: text/number/boolean/enum fields from flat and one-level-nested object schemas (matching the complexity of today's 27 node config shapes); anything the renderer cannot represent falls back to a raw JSON textarea for that node's `config`, scoped to just that node (not the whole definition). This is the same fallback philosophy as keeping the JSON tab as an escape hatch.

**R6 Canvas/JSON parity and validation.** Both views edit the same in-memory `definition` object and share the existing debounced `validateWorkflow` call and its `{valid, errors, warnings}` display; switching tabs never loses unsaved edits. An error on a specific node (by `id`) highlights that node on the canvas, not just in a text list.

**R7 Trigger representation.** Since `trigger` is a single object, not part of `nodes`, it renders as a fixed, non-deletable "start" card at the top of the layout (dagre root), with its own inspector form (`type`: `schedule`/`manual`, `config`). Changing its `type` swaps the config form shown.

**R8 Knowledge Map page (closes SPEC-008 R11).** `/knowledge-map` fetches the already-implemented analyzer/builder API (the existing knowledge-map read endpoints — confirmed present per SPEC-008's "implemented except R11" status) and renders tables as React Flow nodes positioned by `@dagrejs/dagre`, declared relationships as solid edges, inferred relationships as dashed edges labeled with their confidence score. Clicking a table node opens a panel with its columns, PII flags, and business-rule summaries exactly as already returned by the backend. No new backend endpoint; if the existing API's response shape doesn't cleanly map to this view, that gap is called out as an open question below, not silently worked around.

**R9 Settings index page (closes the `/settings` stub).** Replace the `PlaceholderPage` with a real landing page linking to `/settings/system`, `/settings/notifications`, `/settings/models`, `/settings/components`, each with a one-line description. No placeholder text or spec references shown to end users.

**R10 Theme rebuild (v2, reference-driven).** Revise the CSS variable values in `apps/web/app/globals.css` for both the system/light and `data-theme="dark"` blocks (richer surface/border contrast, a distinct accent, tightened spacing) without changing variable *names* `ThemeProvider`/components already depend on, and without introducing a second theming mechanism. Restyle existing primitives in `apps/web/src/components/ui/` (props/APIs stay the same for existing primitives; new variants/primitives are additive, per R11 below). Typography: one font pairing (from `ui-ux-pro-max`'s font-pairing data) applied via existing Next.js font loading conventions already used in `apps/web/app/layout.tsx`.

**R11 New reference-driven primitives and patterns.** Add, as new additive primitives/variants in `apps/web/src/components/ui/` (not replacing any existing primitive's API):
- A segmented progress indicator (a row of small rounded-rect segments, not a single continuous bar), used wherever a count-of-total progress is shown (Agents list cards, the canvas top bar's validation/save state, the Knowledge Map's analysis status).
- A step/row list pattern: circular checkmark/status icon + label + right-aligned status word (e.g. "Done", "Cancelled", "Pending") — used for the node palette's categories, the canvas's validation summary list, and anywhere else a linear status list already exists.
- Filter pills with counts (e.g. `All 12`, `Live 4`, `Draft 3`) replacing the current tab-style filters on the Agents and Runs list pages.
- A dashboard greeting header ("Good afternoon, {name}") for the Dashboard page, reading the logged-in user's name from the existing session/me endpoint.
- Shimmer-block loading skeletons (replacing any plain `Skeleton` usage where a card/list is loading) for the canvas, Knowledge Map, and list pages.

**R12 Full-page canvas route (n8n-style, replaces the embedded canvas tab).** The workflow canvas (R1-R7) moves to its own route, `apps/web/app/(app)/agents/[id]/canvas/page.tsx`, rendered full-viewport (no shared `AppShell` sidebar/top-bar chrome, or a minimized variant of it) with: a dedicated top bar (agent name, live/draft status pill, save state, a back-link to `/agents/{id}`), a collapsible palette, the canvas itself filling the remaining space, and the node inspector opening as an overlay panel (not a permanent third column) when a node is selected. The agent detail page's workflow tab keeps "steps" and "json" sub-tabs plus a prominent "Open canvas" action into the new route; both routes read/write the same `definition` via the same existing save/draft/validate API calls, so edits made in one are reflected when the other is opened next (standard save-then-reload consistency, not live cross-tab sync).

## Contracts

- **API:** none changed. Canvas and Knowledge Map consume existing endpoints only (`GET /v1/nodes`, the workflow validate endpoint, and SPEC-008's existing knowledge-map read endpoints).
- **Data:** none. No migration, no new column, no persisted node position.
- **Interfaces, nodes, events:** none changed in `core/`. This spec touches `apps/web` exclusively.

## Acceptance criteria

1. Given an agent with a multi-node definition, when its workflow tab is opened, then the canvas renders every node and edge from `definition`, laid out top-to-bottom via dagre, with the trigger as a fixed root card.
2. Given the palette, when a node type is dragged onto the canvas, then a new `NodeEntry` is appended to `definition.nodes` with a unique id matching the schema's id pattern and that type's default config.
3. Given two existing nodes, when the user drags from one's output handle to another's input handle, then an `EdgeEntry` is appended and immediately visible.
4. Given a node is selected, when its inspector form is edited, then `definition` updates in place and the same debounced validator that the JSON tab already uses runs, with results shown on canvas (node highlight) and in a summary list.
5. Given an invalid definition (e.g. a dangling edge), when validation runs, then the exact node(s)/edge(s) at fault are highlighted on the canvas, not just reported as text.
6. Given the JSON and Canvas tabs, when the user edits in one and switches to the other, then no edits are lost and both reflect the same `definition`.
7. Given `/knowledge-map`, when the page loads for a connection with an existing schema snapshot and analysis, then it renders tables as nodes and relationships as edges (solid declared, dashed inferred with a confidence label), not the `PlaceholderPage` stub.
8. Given `/settings`, when it loads, then it shows working links to all four real settings subpages, not placeholder text.
9. Given both themes, when `data-theme` is `light` or `dark`, then every existing page (Dashboard, Agents, Runs, Connections, Settings pages, Knowledge Map, the full-page canvas) renders with the new tokens with no unreadable (contrast-failing) text, verified by the existing Playwright/axe setup if present, otherwise a manual pass recorded in this spec's PR.
10. Given an agent's workflow tab, when the user clicks "Open canvas", then `/agents/{id}/canvas` loads full-viewport (no app shell sidebar) with the same node/edge data, and edits saved there are visible back on the agent detail page's "json"/"steps" sub-tabs after a reload.
11. Given the Agents list page, when it loads, then filter pills show live counts per status and progress is shown as a segmented indicator, not a single bar.

## Out of scope

- Persisting canvas-drawn node positions (no `x`/`y` in the workflow schema; adding that is a separate, backend-touching change this spec does not make).
- Real-time multi-user co-editing of the canvas.
- A full custom drag-and-drop form builder for arbitrarily nested node config schemas beyond one level of nesting (falls back to raw JSON per node, per R5).
- Changing `ThemeProvider`/`useTheme`'s API or adding a theme beyond the existing light/dark/system three.
- Any backend, database, or API change.

## Test plan

Vitest component tests for: palette drag-to-add, edge creation, node deletion cascading to edges, inspector form round-tripping into `definition`, JSON/Canvas parity (edit in one, assert the other reflects it). Playwright e2e: open an existing seeded agent, add a node via the canvas, connect it, save, reload, confirm the saved `definition` (fetched via API) contains the new node/edge. Knowledge Map: Playwright test against a connection with a known snapshot, asserting expected table nodes and at least one declared and one inferred edge render. Settings index: Playwright test asserting all four links navigate correctly. Theme: existing `axe` check (if already wired per SPEC-015 R8; otherwise a manual checklist entry) on both themes for every route.

## Docs to update

- `docs/specs/SPEC-008-knowledge-map.md`: update its "Implemented" section to drop the R11 gap note.
- `docs/specs/SPEC-011-builder-and-suggestions.md`: update its "Known gap" note if this spec's canvas work is reused for the builder's Graph view, or explicitly state it remains a separate gap if not.
- `docs/architecture/web-app.md`: document the canvas, its data flow, and the new page structure.
- `docs/product/scope-v1.md`: if it lists "visual workflow graph" as a v1 done-when item, link it to this spec.

## Revision 3: canvas as the primary surface, light-only theme, MCP screens from scratch

The user reviewed the R1-R12 build live and found it still "blunt," generic, and under-featured for real use, and gave direct new requirements:

**R13 Light-only theme, shell redesign.** Remove dark/system theming entirely: simplify `apps/web/src/components/theme.tsx` (no `dark`/`system` modes), remove the two `<ThemeToggle />` render sites (`src/components/layout/TopBar.tsx`, `app/(auth)/layout.tsx`), and strip the `@media (prefers-color-scheme: dark)` and `[data-theme="dark"]` blocks from `globals.css`, keeping and further refining only the light palette. Redesign `AppShell`/`Sidebar`/`TopBar` for a genuinely premium feel (not just restyled tokens): proper visual hierarchy, polished empty states (no bare text-only pages), deliberate spacing/shadows — a full redesign of these shared chrome components, not incremental tweaks.

**R14 Canvas is the primary agent surface.** Clicking an agent in the Agents list navigates directly to `/agents/{id}/canvas` (not the old tabs-based `/agents/{id}` overview page). Everything previously only reachable from the Overview tab must be reachable from the canvas itself, as drawers/panels over the canvas (not a separate page navigation):
- **Settings drawer**: agent name/rename, connection info, publish/pause/resume actions, manual run trigger (the "Manual run input (JSON)" + "Run now" flow that previously lived in Overview).
- **Debug/runs drawer**: a list of recent runs for this agent; selecting one overlays per-node execution status on the canvas nodes (using `StepOut`'s `status`/`error` from `GET /v1/runs/{id}`), and clicking a node while a run is selected fetches and displays that step's actual input/output payload via `GET /v1/steps/{step_id}/payload/{kind}` (`kind`: `input`|`output`) — this is the real, existing API for per-node I/O; there is no `logs` field on `Step`/`StepAttempt`, only `input`/`output`/`error`/timestamps, so "viewing inputs and outputs" means exactly these two payload fetches per step, not a log stream.
- Edge/condition editing (already partly built: drag-to-connect, `when` label edit, node-delete cascades edges) gets a visible delete affordance per edge (not keyboard-only) and a clear "add condition" entry point on an edge.
- The old `/agents/{id}` page (full Runs history list, Versions list) stays reachable via a link from the canvas's settings drawer for the less-frequent, list-shaped views that don't belong on a canvas, but is no longer the default destination.

**R15 "Database to MCP" screens, built from scratch** (no existing frontend at all today — confirmed by a full search of `apps/web/app`). New pages under `apps/web/app/(app)/mcp-endpoints/`:
- List/create page: list existing endpoints; a create flow (pick connection + tables + options per `POST /v1/mcp-endpoints`'s documented fields).
- Detail page: the endpoint's `url` with a copy-to-clipboard action, the one-time `token` shown once at creation (never re-displayed), a well-organized tools table (name, kind read/write, description, tables, columns, max_rows or write_policy, warnings — grouped or visually distinguished by read vs. write), per-tool enable/disable and description edit (`PATCH`), rate limit setting, the calls log (`GET .../calls`, paginated), and a test-call console (`POST .../test-call`) to try any tool and see its real result inline.
- New API client module `apps/web/lib/api-client/mcp.ts` wrapping all of the above (fields confirmed against `docs/api/endpoints/mcp.md`).

**Flagged, not silently worked around:** the user asked for "webhook url if webhook trigger" on the canvas. The backend has **no webhook trigger type** — `workflow.schema.json`'s `trigger.type` enum is only `"schedule"|"manual"`, confirmed via `core/triggers/models.py`'s and `core/engine/models.py`'s check constraints (both literally `IN ('schedule', 'manual')`), and no webhook trigger file exists in `core/triggers/`. (A `webhook` *notification channel* exists inside the `notify` node, which is unrelated.) This spec does not fabricate a webhook URL or a fake trigger option; the canvas's trigger inspector only offers `schedule`/`manual`, matching the real backend. Adding a webhook trigger type is a backend change out of scope for this apps/web-only spec — flagged for a future spec if wanted.

## Open questions

None blocking. R13-R15 build order: shell/theme redesign first (foundational, other work reuses its primitives/nav), then canvas-as-primary-surface and the MCP screens in parallel (independent file sets).
