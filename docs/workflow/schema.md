---
status: approved
owner: core/workflows
last_reviewed: 2026-11-28
purpose: The versioned workflow JSON format, the 11 v1 nodes and the rules every workflow follows.
---
# Workflow format

A workflow is a versioned JSON graph of typed nodes. The engine understands only this format, so
the AI builder, the visual editor and hand-written JSON all produce the same thing.
`docs/workflow/workflow.schema.json` is generated from the Pydantic models (never edited by hand);
SPEC-006 produces it, plus one doc per node in `docs/workflow/nodes/`.

```json
{
  "schema_version": 1,
  "name": "Follow up on stuck orders",
  "trigger": { "type": "schedule", "config": { "cron": "0 9 * * *", "timezone": "UTC" } },
  "budget": { "max_usd_per_run": 0.50 },
  "nodes": [
    { "id": "find", "type": "db_read", "version": 1,
      "config": { "sql": "SELECT order_id, customer_id FROM orders WHERE status = 'pending' AND created_at < now() - interval '7 days'", "max_rows": 500 } },
    { "id": "any", "type": "condition", "version": 1,
      "config": { "expr": "find.row_count > 0" } },
    { "id": "each", "type": "for_each", "version": 1,
      "config": { "items": "find.rows", "max_items": 500 } },
    { "id": "draft", "type": "ai_step", "version": 1,
      "config": { "task": "Write a short, polite follow-up message for this order", "tier": "small",
                  "inputs": { "order": "each.item" }, "output_schema": { "type": "object", "properties": { "message": { "type": "string" } }, "required": ["message"] } } },
    { "id": "mark", "type": "db_write", "version": 1,
      "config": { "sql": "UPDATE orders SET status = 'followed_up' WHERE order_id = :order_id", "params": { "order_id": { "path": "each.item.order_id" } }, "approval": "auto_if_rows_under:100" } },
    { "id": "tell", "type": "notify", "version": 1,
      "config": { "channel": "in_app", "title": "Follow-ups sent", "message": "Followed up on {{ find.row_count }} orders" } }
  ],
  "edges": [
    { "from": "find", "to": "any" },
    { "from": "any", "to": "each", "when": "true" },
    { "from": "each", "to": "draft", "when": "each" },
    { "from": "draft", "to": "mark" },
    { "from": "each", "to": "tell", "when": "done" }
  ]
}
```

## Rules
- Node ids are unique within a workflow. References between nodes use paths: `node_id.field`
  (and `each.item` / `each.index` inside a `for_each` body, only). Paths are resolved by the engine.
  In a `params` map (`db_read`, `db_write`) a value is either a **literal** (any plain JSON value,
  including a string) or a **reference**, written as `{"path": "each.item.order_id"}`; this removes
  any ambiguity between a literal string and a path.
- SQL uses **bound parameters only** (`:name`); values are never spliced into SQL text.
- Text templates use `{{ path }}` substitution only (no logic, no expressions) and are used only in
  message fields (`notify.title`/`.message`, `approval.message`, `ai_step.task`); `\{{` escapes a
  literal `{{`, and a missing or `null` path renders as an empty string.
- `condition.expr` uses a tiny safe expression grammar (comparisons, `and`/`or`/`not`, arithmetic,
  string concatenation, list/`in`, and the closed function set `len`, `is_null`, `contains`,
  `lower`, `upper`, `coalesce`, `abs`); parsed by a hand-written parser with no `eval` and no
  third-party evaluator. The exact grammar, limits and the decision to use a custom grammar instead
  of JSONPath+CEL are fixed by [ADR-004](../adr/ADR-004-expression-language.md).
- **Tree shape (v1):** a workflow is a tree of chains, not a general graph. Exactly one start node
  (no incoming edge); every node is reachable from it; no cycles or self-loops; every node has **at
  most one incoming edge** (no merges or joins — parallel branches arrive in v2). A normal node has
  at most one outgoing edge with no `when`. `condition` has at most one `when: "true"` edge and one
  `when: "false"` edge (at least one of the two required). `for_each` has exactly one `when: "each"`
  edge (the per-item chain, run once per item up to `max_items`) and at most one `when: "done"` edge
  (run once after all items); the nodes reachable through `each` are the loop body and must not
  connect back to nodes outside it. **Nested `for_each` is rejected** (`nested_for_each`, SPEC-007
  R4/engine v1 limitation): a `for_each` node cannot itself be inside another `for_each`'s `each`
  body.
- A path may only reference `trigger`, an ancestor node in the tree, or (inside a loop body only)
  that loop's `item`/`index`; only the first field after the node id is checked against the node's
  declared outputs, deeper segments (`rows[0].anything`) are not.
- `transform`'s `filter`/`map` operations have their **own**, separate `item` (SPEC-007 R4): it is
  the current row of the list being transformed, scoped only to that operation's own expression —
  unrelated to a `for_each` node's loop-body `item`/`index` above, and not a path root a node's
  other config fields can reference.
- Every node has `type` + `version`; a workflow has `schema_version`. Old versions are migrated by
  code in `core/workflows/migrations/`, never by hand.
- Published workflow versions are immutable; editing creates a new draft version.
- `budget.max_usd_per_run` is logged and shown in v1; enforced as a hard stop in v2.
- Limits: at most 50 nodes, 60 edges, 256 KB of JSON; node ids match `^[a-z][a-z0-9_]{0,39}$`;
  expressions are at most 500 characters. Unknown fields are rejected everywhere.

## Node catalog (v1)
| Node | Category | Side effects | Key config | Outputs |
| --- | --- | --- | --- | --- |
| `schedule` | trigger | none | `cron`, `timezone` | `scheduled_for` |
| `manual` | trigger | none | optional `input_schema` (JSON Schema) | `input` |
| `db_read` | data | reads database | `sql` (single SELECT), `params`, `max_rows` (default 500, max 10 000), `timeout_s` (default 30) | `rows`, `row_count`, `truncated` |
| `db_write` | data | **writes database** | `sql` (UPDATE or INSERT only), `params`, `expected_max_rows`, `approval` (`auto`, `always`, `auto_if_rows_under:N`; the policy engine has the final say) | `affected_rows`, `undo_ref` |
| `transform` | data | none | declarative `operations`: `select`, `rename`, `filter`, `map`, `count`, `sum`, `group_by` | `result` |
| `ai_step` | ai | model call | `task`, `tier`, `inputs` (paths), `output_schema`, `max_output_tokens` | `output` (validated), `usage` |
| `decide` | ai | model call | `input` (path), `questions[]` (id, prompt, kind `choice` \| `score` \| `boolean`, choices) | `decisions` (per question: choice, score, probability) |
| `condition` | flow | none | `expr` | branches `true` / `false` |
| `for_each` | flow | none | `items` (path), `max_items` (default 100, max 1000) | per-item `item`, `index`; `results` |
| `approval` | human | waits for a person | `message`, `timeout` (default 7 days), `on_timeout` (`reject` \| `expire`) | `decision`, `decided_by`, `reason` |
| `notify` | output | **sends notification** | `channel` (`email` \| `webhook` \| `in_app`), `to` / `channel_id`, `title`, `message` | `delivery_status` |

Each node doc (`docs/workflow/nodes/<node>.md`) follows the template in
[`nodes/_template.md`](nodes/_template.md): purpose, category, side effects,
policy hooks, config table, inputs, outputs, behavior, errors and retries, cost, example.

## Lint (SPEC-011 R7.4)

`core/workflows/lint.py`'s `lint_workflow()` runs on top of a structurally valid workflow (after
`validate()` passes) and returns warnings, never errors: `POST /v1/workflows/validate` merges them
into its `warnings`, and the plain-English builder's `build_lint` step runs the same function.

| Code | Meaning |
| --- | --- |
| `write_without_where` | A `db_write` `UPDATE` has no `WHERE` clause (would affect every row); `INSERT` is exempt. |
| `pii_to_model` | A column that looks like PII by name flows from a `db_read`'s `SELECT` list into an `ai_step`'s `inputs`. |
| `large_loop` | A `for_each.max_items` exceeds 200. |
| `auto_approval_requested` | A `db_write` has `approval: auto`. The plain-English builder rewrites this to `always` itself (and records the rewrite as a warning) before persisting; `POST /v1/workflows/validate` only reports it, since a hand-edited draft isn't rewritten automatically. |
