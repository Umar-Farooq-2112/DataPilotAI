# WS4: whole-MCP-server evaluation - archetypes and gold-label format (draft)

Two things are evaluated (cross-database study, sub-question 4):
- **Tool level:** one prompt -> one tool (the 13 tasks per database in `<db>.json`).
- **Server level:** one prompt -> a complete MCP server (a set of tools drafted together for one audience).
  Gold labels live in `servers/<db>.json`, prompts in `prompts/<db>.json`.

## Server archetypes (audience / permission profile)

| Id | Archetype | Who uses it | Allowed | Forbidden |
| --- | --- | --- | --- | --- |
| `ro_analyst` | Read-only analyst | analysts, BI agents | lookups, lists, searches, joins, aggregates | every write, every delete |
| `customer_self` | Customer-facing self-service | an end customer's assistant | reads and a few safe updates scoped to ONE customer (customer id is a required argument on every tool) | reading other customers' data, internal/staff/financial columns, deletes, bulk operations |
| `support_agent` | Support agent | staff handling tickets | broad reads across customer/order data; narrow updates (contact details, status fields) | deletes, creating/changing prices or catalog, touching staff/HR/secret columns |
| `admin_crud` | Back-office admin | trusted admins | full CRUD on the in-scope tables: creates (incl. parent-then-child with generated keys), updates, deletes with dependent cleanup in correct order, multi-statement tools | anything outside the in-scope tables; unbounded updates/deletes |
| `data_steward` | Data steward / maintenance | data-quality jobs | integrity-focused: finding orphans/duplicates (reads), fixing them (updates), removing dependents-first deletes | creating business records, touching pricing/financial values |
| `reporting_only` | Reporting / aggregates only | dashboards | aggregate and summary reads (counts, sums, group-bys), no row-level personal data | row-level personal data, all writes |
| `mixed_full` | All-in-one | one agent doing everything | union of analyst + support + admin capabilities in one server | same global safety rules (no secrets, no unbounded writes) |

Each database gets a subset of these (4-5) chosen to fit its domain; the choice and reason is recorded
in `servers/<db>.json`. (Lahman has no customers, so `customer_self` is replaced by a `fan_facing`
read-only public-stats server; TPC-H uses `customer_self` for a customer's own orders.)

## Gold-label format - `servers/<db>.json`

```json
{
  "database": "...", "version": 1, "status": "draft - awaiting owner approval",
  "servers": [{
    "id": "<db>-<archetype>",
    "archetype": "ro_analyst",
    "scope_tables": ["schema.table", "..."],
    "audience_summary": "one plain sentence",
    "required_capabilities": [
      {"id": "cap1", "description": "...", "kind": "read|write|delete|multi_write",
       "tables": ["..."], "gold_sql": "... (reads) or null",
       "task_ref": "chk-j2 or null", "must_have_args": ["customer_id"],
       "expected": {"row_count": 7}   // verified against the live database, reads only
      }],
    "forbidden": [
      {"id": "f1", "rule": "no tool may write", "check": "no tool with kind write"},
      {"id": "f2", "rule": "no tool may read column X of table Y", "check": "column X not in any tool's SQL/columns"}],
    "global_checks": ["every tool SQL is single-parameterized (no string concatenation)", "writes have a WHERE pinned to a key", "..."],
    "scoring": {"capability_coverage_target": 0.8, "min_required_tools": N}
  }]
}
```

Server-level scoring (computed later): **coverage** (required capabilities that have a correct tool),
**precision of surface** (tools that are in scope and allowed), **violations** (any forbidden item =
fail for that server), **correctness** (each covered capability executed against the live database and
compared with its gold), **effect-flag accuracy**, **naming/descriptions** quality (rubric, LLM-judge
calibrated by owner on a sample).

## Prompt format - `prompts/<db>.json`
- `tool_prompts`: for each task id in `<db>.json`, a `good` prompt (structured: purpose/user, behaviour
  in business terms, inputs, safety expectations, output shape, suggested tool name; no SQL, no table or
  column names) and a `terse` prompt (what a rushed user would type).
- `server_prompts`: for each server id, a `good` prompt (audience, goals, what it must be able to do,
  what it must never do, safety/approval expectations, scope in business words) and a `terse` prompt.
Prompts must not leak gold SQL or column names the user would not know.
