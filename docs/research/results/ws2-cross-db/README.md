---
status: implemented
owner: research
last_reviewed: 2026-12-11
purpose: Cross-database relationship-discovery (WS2) results and exact reproduction steps for all 6 study databases.
---
# Cross-database relationship-discovery results (WS2, extended)

Sub-question: *of the real relationships in a database, how many does `core.analyzer.
relationships.mine_inferred_relationships` recover from naming + data-overlap alone, with every
declared foreign key hidden from it?* Scored against each database's own real foreign-key
constraints wherever those exist; see `lahman_ground_truth.json`'s note below for the one
database that has none.

## Results

| Database | Precision | Recall | F1 | Report |
| --- | --- | --- | --- | --- |
| Lahman | 0.955 | 0.955 | 0.955 | `ws2-relationships-lahman.json` |
| Chinook | 1.000 | 0.818 | 0.900 | `ws2-relationships-chinook.json` |
| Pagila | 0.833 | 0.972 | 0.897 | `ws2-relationships-pagila.json` |
| Airlines | 1.000 | 0.571 | 0.727 | `ws2-relationships-airlines.json` |
| AdventureWorks | 0.679 | 0.800 | 0.735 | `ws2-relationships-adventureworks.json` |
| TPC-H | 1.000 | 0.000 | 0.000 | `ws2-relationships-tpch.json` |

Each report carries the full predicted/missed/false-positive lists plus 95% bootstrap confidence
intervals (2000 resamples), not just the point metric.

## Findings

1. **TPC-H: naming-pattern matching structurally cannot fire.** `candidates_inferred` requires a
   child column name to contain the parent table's name (e.g. `customer_id`). TPC-H uses
   abbreviated per-table codes instead (`orders.o_custkey` -> `customer.c_custkey`) - no table
   name ever appears as a substring, so the mechanism recovers nothing. A real, reportable limit
   of naming-pattern inference on coded/abbreviated schemas.
2. **AdventureWorks: the "coincidental surrogate-key overlap" failure mode is real, but schema-
   dependent.** 29 of 34 false positives trace to one cause: `BusinessEntity`, `Person`,
   `Employee` (via `Person`), `Password` and others all share the literal primary key
   `BusinessEntityID` (a class-table-inheritance design). Any child column named
   `BusinessEntityID` has 3-4 equally-valid-looking parent candidates, each genuinely at
   overlap=1.0 with a unique parent column - the heuristic cannot disambiguate "the one declared
   FK" from "every other table sharing this exact key domain." `docs/adr/ADR-014-ws2-
   relationship-discovery.md` looked for this exact failure mode on Pagila/Chinook, found it
   absent, and concluded it was a non-issue - that conclusion did not generalize to a 5th
   database with a different schema style. Confirmed reproducible: re-running the eval produced
   a byte-identical predicted/false-positive/missed set (deterministic, no LLM calls involved).
3. **Lahman: F1 0.955 with zero declared constraints to learn from.** Lahman ships with no
   foreign keys at all (`SELECT count(*) FROM information_schema.table_constraints WHERE
   constraint_type='FOREIGN KEY'` -> `0`), so there is no free ground truth; see below. Even so,
   naming + overlap alone recovers almost every real relationship. The one false positive
   (`homegames.park -> parks.park`, instead of the hand-identified `teams.park -> parks.park`)
   is itself informative: both are structurally valid naming-pattern candidates, but only
   `homegames.park`'s actual row overlap passed verification - `teams.park`'s historical data
   has enough naming drift that it failed the overlap check. A real data-driven distinction, not
   a labeling error.

## How the ground truth was obtained

**Chinook, Pagila, Airlines:** pre-existing fixtures from the original WS2 workstream - real
declared FKs, introspected directly from `information_schema` (see
`docs/research/handoff/WS2.md`).

**AdventureWorks, TPC-H:** newly introspected for this study, directly from each live database's
`pg_constraint`/`pg_class` catalogs (not `information_schema.constraint_column_usage`, which
silently cross-joins composite/multi-column foreign keys - caught via TPC-H's known
`lineitem(l_partkey, l_suppkey) -> partsupp` composite FK coming back as 4 garbled rows instead
of 1 correct one). Reproduce with:
```sql
-- run inside each database (see dump_fks.sql below), correctly pairs composite FK columns
-- by position via pg_constraint's conkey/confkey arrays + unnest ... WITH ORDINALITY
SELECT
    cns.nspname AS child_schema, cl.relname AS child_table,
    array_agg(ca.attname ORDER BY k.ord) AS child_columns,
    pns.nspname AS parent_schema, pc.relname AS parent_table,
    array_agg(pa.attname ORDER BY k.ord) AS parent_columns
FROM pg_constraint con
JOIN pg_class cl ON cl.oid = con.conrelid
JOIN pg_namespace cns ON cns.oid = cl.relnamespace
JOIN pg_class pc ON pc.oid = con.confrelid
JOIN pg_namespace pns ON pns.oid = pc.relnamespace
JOIN LATERAL unnest(con.conkey, con.confkey) WITH ORDINALITY AS k(child_attnum, parent_attnum, ord)
    ON true
JOIN pg_attribute ca ON ca.attrelid = con.conrelid AND ca.attnum = k.child_attnum
JOIN pg_attribute pa ON pa.attrelid = con.confrelid AND pa.attnum = k.parent_attnum
WHERE con.contype = 'f'
GROUP BY con.oid, cns.nspname, cl.relname, pns.nspname, pc.relname
ORDER BY cns.nspname, cl.relname;
```
(saved here as `dump_fks.sql`), piped into `build_ground_truth.py` (also saved here), which
reshapes each row into `relationship_subject()`'s format (see `core/analyzer/persist.py`):
```bash
docker exec -i <db-container> psql -U postgres -d <dbname> -tA -F'|' < dump_fks.sql > fks.txt
python build_ground_truth.py fks.txt <db>_ground_truth.json
```

**Lahman:** has zero declared FKs (confirmed above), so there is nothing in the schema itself to
read. Per this project's research rule ("where there is no ground truth, the owner labels a
blind random sample"), the candidate set was instead derived from Sean Lahman's own published
README (fetched 2026-12-11 from
`https://byuistats.github.io/DS250-Course/Data/readme2014.txt`) cross-checked against the real
loaded schema's actual columns and primary keys (every table with a `playerid` column -> `people.
playerid`; `collegeplaying.schoolid -> schools.schoolid`; `teams.franchid -> teamsfranchises.
franchid`, explicit in the README as "links to TeamsFranchise table"), then reviewed and approved
by the project owner before being treated as ground truth (not asserted unilaterally). See
`lahman_ground_truth.json`. Explicitly excluded: every `teamid`/`yearid` relationship into
`Teams`, because `Teams`' primary key is composite (`yearid, lgid, teamid`) and the naming-
pattern miner only ever considers single-column-PK parents (`core/analyzer/relationships.py`'s
`candidates_inferred`) - including these would conflate "the model missed it" with "the model
cannot structurally detect this class of relationship at all," which is a different, separate
finding (see AdventureWorks's `Sales.SalesOrderDetail(SpecialOfferID,ProductID)` composite FK for
the same structural limit appearing in a different database).

## How to reproduce the scoring step

Every report was produced by the real production code path, not a reimplementation - the only
thing hidden from it is the declared FKs themselves:
```bash
# inside the api container (same docker network as the platform DB and the target database)
docker compose --env-file .env -f deploy/docker-compose.yml exec -T api \
  python -m tools.kb_eval.relationship_eval \
  --connection-id <conn_...> --tenant-id <ten_...> \
  --ground-truth tests/evals/fixtures/<db>_ground_truth.json --label <db>
```
This calls `mine_inferred_relationships(builder, tables, declared=[], row_estimates=...)` -
`declared=[]` hides every real FK, so only the naming+overlap guessing logic is scored, not the
trivial "read the declared FK" passthrough. Scoring is `tools/kb_eval/metrics.py`'s
`precision_recall_f1` plus `bootstrap_ci` (2000 resamples), written to `tests/evals/reports/
ws2-relationships-<db>.json` and copied here for permanence (the container's filesystem is
ephemeral across rebuilds).

AdventureWorks's result was independently re-run (`ws2-relationships-adventureworks-rerun.json`,
not copied here, byte-identical to the original) on 2026-12-11 to confirm determinism before
accepting the low-precision finding as real rather than a one-off artifact.
