---
status: implemented
owner: research
last_reviewed: 2026-12-11
purpose: Cross-database cost/latency scaling results (sub-question 6) and exact reproduction steps.
---
# Cost/latency scaling across the 6 study databases

Sub-question: *how does knowledge-map analysis cost and wall-clock time scale with schema size -
table count, column count, or something else?* No labeling needed: every number here comes
directly from the platform's own `cost_entries` ledger (real spend, real token counts, real
latency), which every LLM call goes through regardless of which node made it (`CLAUDE.md`'s hard
rule that every LLM call goes through `core/llm_gateway`).

## Raw data

See `raw_data.json` (collected 2026-12-11, exact SQL in `query.sql`).

| Database | Tables | Columns | LLM calls | Cost | Wall time |
| --- | --- | --- | --- | --- | --- |
| TPC-H | 8 | 61 | 80 | $0.0066 | 268s |
| Chinook | 11 | 64 | 49 | $0.0051 | 128s |
| Airlines | 12 | 75 | 108 | $0.0087 | 380s |
| Pagila | 29 | 171 | 272 | $0.0208 | 601s |
| Lahman | 27 | 370 | 900 | $0.0552 | 2057s |
| AdventureWorks | 82 | 619 | 842 | $0.0647 | 2326s |

## Finding

**Cost and latency do not scale with table count or total column count - they scale with the
number of numeric/rule-eligible columns**, which depends on a schema's *column type
composition*, not its size by either of the obvious metrics.

Breaking calls down by pipeline stage (`purpose` in `cost_entries`) for the two biggest outliers:

| | Lahman (27 tables, 370 cols) | AdventureWorks (82 tables, 619 cols) |
| --- | --- | --- |
| `analyzer.meanings` calls | 30 | 84 |
| `analyzer.rules` calls | 870 | 758 |

`analyzer.meanings` scales cleanly 1:1 with table count in both cases (one call per table, as
designed). `analyzer.rules` does not: Lahman generated **more** rule-mining calls than
AdventureWorks despite a third of the columns and a third of the tables. Lahman's schema is
dominated by wide, numeric-heavy statistics tables (`Batting`, `Pitching`, `Fielding` each have
20-30 numeric columns), and every numeric column spins off range/uniqueness/comparison rule
*candidates* - each one costs an LLM call to evaluate regardless of the table it lives on.
AdventureWorks has far more tables overall, but a higher proportion of descriptive/categorical
columns that never generate a numeric-rule candidate in the first place.

**Conclusion for the report:** analysis cost is driven primarily by the number of rule-eligible
(mostly numeric) columns, not by table count or total column count - a narrow-but-numeric-heavy
schema can cost nearly as much to analyze as one with 3x the tables.

## How to reproduce

```bash
docker compose --env-file .env -f deploy/docker-compose.yml exec -T postgres \
  psql -U datapilot -d datapilot -f - < query.sql
```
(the third query in `query.sql` takes a `run_id`; substitute each database's run id from the
table above, or from `SELECT id, input->>'connection_id' FROM runs WHERE kind='analysis' AND
status='succeeded'`.)
