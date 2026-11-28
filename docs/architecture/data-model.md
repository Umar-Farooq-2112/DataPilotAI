---
status: approved
owner: core/common
last_reviewed: 2026-11-28
purpose: Target tables, columns and indexes of the platform database (finalized by SPEC-002).
---
# Data model (platform database)

One Postgres database holds all platform state. SPEC-002 turns this into migrations and updates
this doc with exact types. Every table also has: `id` (text primary key, prefixed ULID),
`tenant_id` (text, not null), `created_at`, `updated_at` (timestamptz, UTC).

Customer data is **not** stored here: only statistics, small masked samples and references.
Secrets are **not** stored here: only `*_secret_ref` pointers into the secrets store.

## Identity
| Table | Key columns |
| --- | --- |
| `tenants` | name |
| `users` | email, password_hash, role (`admin` in v1) |
| `projects` | name |

## Connections and the knowledge map
| Table | Key columns | Notes |
| --- | --- | --- |
| `connections` | project_id, name, engine (`postgres`), host, port, database, ssl_mode, read_secret_ref, write_secret_ref (nullable), status (`untested` \| `ready` \| `failed`), last_tested_at, last_error | Passwords never stored |
| `schema_snapshots` | connection_id, snapshot (JSONB), content_hash, taken_at | Immutable; a new row per analysis |
| `knowledge_items` | connection_id, snapshot_id, kind (`table_meaning` \| `column_meaning` \| `relationship` \| `rule` \| `trend`), subject (`table` or `table.column`), title, body (JSONB, shape depends on kind), evidence (JSONB), confidence (numeric 0–1), status (`suggested` \| `confirmed` \| `rejected`), edited_by_user (bool), decided_by, decided_at | Rules: see [rules](../knowledge-map/analysis.md) |
| `suggestions` | connection_id, kind (`agent` \| `mcp_tool` \| `workflow`), title, description, rationale, knowledge_item_ids (text[]), status (`new` \| `built` \| `dismissed`), built_agent_id | |

## Agents and workflows
| Table | Key columns | Notes |
| --- | --- | --- |
| `agents` | project_id, connection_id, name, status (`draft` \| `practice` \| `live` \| `paused`), current_workflow_id | |
| `workflows` | agent_id, version (int), schema_version (int), definition (JSONB), status (`draft` \| `published`), published_at | Unique (agent_id, version); immutable once published |
| `triggers` | agent_id, type (`schedule` \| `manual`), config (JSONB), next_fire_at, enabled | |

## Execution
| Table | Key columns | Notes |
| --- | --- | --- |
| `runs` | agent_id, workflow_id, mode (`practice` \| `live`), trigger_type, status (`queued` \| `running` \| `waiting_approval` \| `succeeded` \| `failed` \| `cancelled`), idempotency_key (unique), cost_usd, started_at, ended_at, error | idempotency_key = hash(trigger_id, scheduled_for) prevents double firing |
| `steps` | run_id, node_id, node_type, item_index (nullable, for `for_each`), attempt, status, input_ref, output_ref, error, cost_usd, started_at, ended_at | Large inputs and outputs live in object storage; refs here |
| `step_queue` | step_id, ready_at, lease_owner, lease_expires_at, priority | Claimed with `FOR UPDATE SKIP LOCKED` |
| `side_effects` | idem_key (unique), step_id, kind, status (`started` \| `done`), result (JSONB) | The exactly-once record |
| `approvals` | run_id, step_id, action (JSONB), preview (JSONB), status (`pending` \| `approved` \| `rejected` \| `expired`), decided_by, decided_at, reason, expires_at | |
| `undo_log` | step_id, connection_id, table_name, primary_key (JSONB), before (JSONB), after (JSONB), applied_at, undo_status (`none` \| `undone` \| `conflict`), undone_at | Written in the same transaction as the write |

## Models and cost
| Table | Key columns |
| --- | --- |
| `llm_providers` | name, kind, config (JSONB, non-secret), api_key_ref, enabled |
| `model_routes` | tier (`small` \| `mid` \| `top` \| `decide`), position, provider_name, model, mode, capabilities_override (JSONB) |
| `model_prices` | provider_kind, model, input_per_mtok, output_per_mtok, cached_input_per_mtok, effective_from |
| `cost_entries` | run_id, step_id, purpose, provider, model, tokens_in, tokens_out, cached_tokens, usd, latency_ms, status (`ok` \| `error`), error_class |

## Delivery and notifications
| Table | Key columns |
| --- | --- |
| `notification_channels` | project_id, type (`email` \| `webhook`), name, config (JSONB, secrets as refs) |
| `notifications` | run_id (nullable), channel_type, kind, title, body, payload (JSONB), status (`unread` \| `read` \| `sent` \| `failed`) |
| `channel_endpoints` | project_id, connection_id, type (`mcp`), scope (JSONB: tables and tools), token_hash, enabled |
| `audit_log` | actor, action, subject_type, subject_id, details (JSONB), at |

## Indexes that matter
- `step_queue (ready_at) WHERE lease_owner IS NULL`
- `side_effects (idem_key)` unique · `runs (idempotency_key)` unique
- `runs (agent_id, started_at DESC)` · `steps (run_id)` · `cost_entries (run_id)`
- `approvals (status) WHERE status = 'pending'`
- `knowledge_items (connection_id, kind, status)`
- Row-level security on `tenant_id` is prepared in v1 (column everywhere) and enabled in v2.
