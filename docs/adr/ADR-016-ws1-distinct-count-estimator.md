---
status: proposed
owner: research
last_reviewed: 2026-12-08
purpose: Decision record for WS1's remaining open question - how to estimate distinct counts on a sampled (approximate) table, now that the baseline has measured pg_stats.n_distinct against raw sampled COUNT(DISTINCT) on more than one planted shape.
---
# ADR-016: use `pg_stats.n_distinct` as the primary distinct-count estimator on an approximate table, when fresh; keep raw sampled `COUNT(DISTINCT)` only as the fallback

**Status:** proposed (owner-delegated scope per the WS1 primer's own "measure, don't assume either way" framing; same delegation pattern as ADR-014/ADR-015)
**Date:** 2026-12-08
**Decided in:** this ADR (no separate SPEC yet - implementation below is the usual same-day,
owner-approved "whatever required" pattern used for ADR-015)

## Context
`docs/research/handoff/WS1.md`'s baseline measured, on one planted high-cardinality column
(`high_card_val`, 20,000 rows, 18,000 true distinct values): raw sampled (unscaled)
`COUNT(DISTINCT)` at **89.3% relative error**, vs. Postgres's own free `pg_stats.n_distinct`
(populated by `ANALYZE`) at **0% error** on the same data. The primer's own item 3 named exactly
this question - does `pg_stats` beat, match, or lag `BoundedQueryBuilder`'s sampled estimate -
and the handoff's quiz question 2 flagged that one data point should not decide a general policy.

**Extra measurement run for this ADR** (same planted table, same container, real
`uv run pytest tests/evals/test_sampling_eval.py -v`, 2026-12-08;
`tests/evals/reports/ws1-sampling.json`), two more shapes:

| Column | True distinct | Sampled (10%, unscaled) | Relative error | `pg_stats.n_distinct` | Relative error |
|---|---|---|---|---|---|
| `high_card_val` (original) | 18,000 | 1,953-1,995 (varies run to run - fresh `TABLESAMPLE` draw) | 88.9-89.2% | 18,000.0 | **0%** |
| `low_card_val` (5 distinct values, uniform) | 5 | 5 | **0%** | 5.0 | **0%** |
| `skewed_val` (1 dominant value, 90% of rows, + 2,000 singleton tail values) | 2,001 | 188-197 | 90.2-90.6% | 2,001.0 | **0%** |

Also ran the real production path end to end (not a fabricated `ResultSet`): the actual
`profile_table` orchestrator over the real `BoundedQueryBuilder`/`QueryExecutor`/`validate_sql`/
`PostgresConnector` pipeline, immediately after a real `ANALYZE`. All three columns came back
with `distinct_count_source == "pg_stats"` and `distinct_count` exactly matching the true value -
confirming the validator change below actually lets this query through end to end, not only in
isolated unit tests.

**Honest limitation, not glossed over:** this table has 20,000 rows, well under Postgres's
default `ANALYZE` sample size (`300 * default_statistics_target` = 300 * 100 = 30,000 rows), so
`ANALYZE` reads the *entire* table every time regardless of shape - `pg_stats.n_distinct` landing
on the exact true value on all three shapes here is consistent with that (it is effectively doing
a full scan), not yet evidence that `pg_stats` stays this accurate on a table where its own
sample is a small fraction of a much larger table (the regime `ANALYZER_FULL_SCAN_MAX_ROWS`
exists for in the first place). This is the same "one data point" caveat as before, one level
down - flagged in "Consequences" as something the next real multi-million-row test-database run
must check, not assumed resolved here.

**What the three shapes do add, honestly:**
- The naive "scale the sampled count by the inverse sample fraction" idea (candidate (c) below)
  would have been *actively harmful* on `low_card_val`: raw sampled already landed on the exact
  true value (5/5, 0% error) because a 10% sample of a 5-value column almost certainly contains
  every value; multiplying by 10 would have invented a wrong answer (~50) out of a correct one.
  This is a real, measured reason to reject naive scaling as a general fix, not just a
  theoretical one.
- The skewed shape (one dominant value + a long tail of singletons) is the shape most likely to
  break `pg_stats` in general (Postgres's planner-oriented statistics are known to under-sample
  rare/tail values) - it did not break here, for the size reason above, but it is the shape most
  worth re-checking on a real large database.

## Decision
Use `pg_stats.n_distinct` as the primary distinct-count estimator for a column on an approximate
(sampled) table, **when `pg_stats` has a row for that exact column and the table's `ANALYZE` is
fresh** (`pg_stat_user_tables.last_analyze`/`last_autoanalyze`, not both null, and the more recent
of the two no more than `PG_STATS_FRESHNESS_MAX_AGE = 7 days` old - a declared judgment call, not
a measured-optimal value, same caveat style as `UNIQUE_APPROXIMATE_CONFIDENCE_PENALTY`). Fall
back to the current raw sampled `COUNT(DISTINCT)` only when `pg_stats` has no row, or its
`ANALYZE` is stale or absent - never silently reuse a stale statistic. This is option (b) from
the task's candidate list, combined with a lightweight version of (d): `ColumnProfile` now carries
`distinct_count_source: Literal["exact_scan", "sampled_raw", "pg_stats"]` so any downstream
consumer can see which estimator actually produced the number, in addition to the existing
`distinct_count_approximate` flag.

**Implementation, going through the gateway, not around it (`core/analyzer/profiling.py`):**
- `build_pg_stats_distinct_query(schema, table, column)` and
  `build_pg_stats_freshness_query(schema, table)`: pure `BuiltQuery` builders (the same pattern as
  every other analyzer query), run through `BoundedQueryBuilder.run()` exactly like any other
  bounded query - never a direct, unvalidated connector call.
- `core/db_gateway/validator.py`'s `validate_sql` previously rejected **any** reference to
  `pg_catalog.pg_stats`/`pg_stat_user_tables` (the existing `_SYSTEM_SCHEMAS` block, which exists
  to stop a query from reading `pg_proc`, `pg_authid`, etc.) - a real architectural fact found
  while implementing this, not anticipated going in. Added a narrow, explicit exception
  (`_SYSTEM_STATS_VIEWS`, `_reject_unsafe_stats_view_query`): these two specific system views are
  allowed, but **only** alone (never joined with another table, so there is no ambiguity about
  which columns belong to which table) and **only** a fixed, explicit column allow-list
  (`schemaname`, `tablename`/`relname`, `attname`, `n_distinct`, `last_analyze`,
  `last_autoanalyze`) - never `pg_stats.most_common_vals`/`histogram_bounds`, which are
  themselves excerpts of real customer column values and would otherwise leak raw data around
  the masking guardrail (R4) through a system catalog, including through the same validator path
  used by LLM-authored MCP tool SQL (`core/channels/mcp/execute.py`,
  `core/channels/mcp/synthesize.py` also call `validate_sql`, so this had to be a genuinely safe
  general exception, not something scoped only to this one caller). New fixtures added to
  `tests/fixtures/sql/allowed.json` (the two safe queries) and `rejected.json` (an unsafe-column
  query, a query joining a stats view with a customer table) so the corpus documents and
  regression-tests the boundary.
- **A real gap found in review, same day, and fixed before merge:** the column allow-list loop
  walked `exp.Column` nodes, but `SELECT *` parses to a separate `exp.Star` node that produces no
  `exp.Column` at all - so `SELECT * FROM pg_catalog.pg_stats WHERE tablename = :t` sailed through
  the allow-list untouched and would have returned every column, including the exact
  `most_common_vals`/`histogram_bounds` leak this exception exists to prevent. Fixed by explicitly
  rejecting `exp.Star` against either stats view before the per-column check runs; a new
  `pg_stats_select_star_leaks_most_common_vals` case in `tests/fixtures/sql/rejected.json`
  regression-tests it.
- `estimate_distinct_from_pg_stats`: converts `pg_stats.n_distinct`'s dual representation
  (absolute count when positive, `-(distinct/total)` when negative, for near-unique columns) to
  an absolute estimate - same conversion the eval script already did inline.
- `pg_stats_is_fresh`: the freshness check above. Found and fixed a real bug while wiring this
  through the actual gateway (not caught by unit tests against a hand-built `ResultSet`):
  `PostgresConnector._execute` always serializes `datetime` values to ISO strings
  (`make_row_json_safe`) before a `ResultSet` ever reaches analyzer code - a live `datetime`
  object never arrives in production, only in a fabricated test `ResultSet`. Added
  `_parse_db_timestamp` so `pg_stats_is_fresh` accepts either.
- `profile_table`: one freshness check per table (not per column), then per column, if the table
  is approximate and fresh, one `pg_stats` lookup; `parse_column_profile` decides the final
  `distinct_count`/`distinct_count_source` from (`approximate`, `pg_stats_fresh`,
  `pg_stats_n_distinct`).

## Alternatives considered
- **(a) Keep raw sampled `COUNT(DISTINCT)` (do nothing).** Rejected: clearly worse on all three
  measured shapes where sampling and `pg_stats` differ (high-cardinality: 89% vs. 0% error;
  skewed: 90% vs. 0% error); not worse only on the low-cardinality shape where both are already
  exact. One planted table is not a large evidence base, but it is evidence in exactly one
  direction, on three different shapes, with zero counter-examples found.
- **(c) Scale the sampled count by the inverse sample fraction (naive correction).** Rejected,
  with a measured reason, not just the literature's `sqrt(n/r)` floor (Charikar et al. 2000,
  already cited in the primer): on `low_card_val`, raw sampled already landed on the exact
  answer (a 10% sample of 5 values almost certainly contains all 5); multiplying by 10 would have
  *introduced* an 10x error where none existed. A single global scaling factor cannot be right
  for both the low-cardinality and high-cardinality regimes at once - this is exactly why the
  primer's "idea 1" treats this as a hard floor, not a correctable bias.
- **(d) alone, with no estimator change (error bars only).** Rejected as insufficient on its own:
  attaching a confidence qualifier to a number that is 89% wrong doesn't make the number less
  wrong, it only documents that it might be. Adopted as a small addition instead
  (`distinct_count_source` on `ColumnProfile`), combined with (b), rather than as a replacement
  for fixing the estimator itself. A full statistical error bar (a confidence interval on the
  sampled estimate) was not built - no variance estimator for `COUNT(DISTINCT)` under Bernoulli
  sampling was implemented or measured here; `distinct_count_source` is a qualifier (which method
  produced this number), not an interval, a smaller and cheaper thing to ship accurately.

## Consequences
- Easier: a column profile on an approximate table that happens to have a fresh `ANALYZE` (common
  in practice - autovacuum runs regularly on an actively-used database) now reports a
  distinct-count estimate close to the literature's error floor for sampling alone, at zero extra
  query cost beyond one small catalog lookup per table plus one per column.
- Harder: the validator (`core/db_gateway/validator.py`) now has a second kind of table
  allow-list logic (customer tables via `allowed_tables`, vs. these two system views via a fixed
  column allow-list) - a reviewer auditing "what can this gateway read" now has two shapes to
  check, not one. Mitigated by keeping the exception as narrow as possible (two views, explicit
  columns, no joins) and testing the boundary in the SQL corpus.
- Must watch: **this ADR's own measurement is still thin** on the regime that matters most -
  all three planted shapes here fit inside `ANALYZE`'s own full-table sample size (20,000 rows <
  30,000-row default sample), so `pg_stats` effectively did a full scan every time. The real test
  is a column on a genuinely large table (tens of millions of rows) where `ANALYZE`'s own sample
  is a small fraction of the table - not measured in this ADR, and the next real run against a
  large test database (per `RESEARCH_PLAN.md`'s dev/test split discipline) must check this before
  treating the policy as settled for that regime.
- Must watch: `PG_STATS_FRESHNESS_MAX_AGE = 7 days` is a declared guess. If a future eval finds
  stale-but-within-7-days `pg_stats` rows producing bad estimates (e.g. right after a large bulk
  load that hasn't triggered autovacuum yet), tighten the threshold or add a row-count-delta
  check (`pg_stat_user_tables.n_live_tup` vs. the table's current estimated row count) instead of
  only a time-based one.
- Reversal criterion: if a large-table test-database run finds `pg_stats` meaningfully worse than
  raw sampling once its own sample is genuinely a small fraction of the table, prefer raw sampled
  `COUNT(DISTINCT)` (or revisit HyperLogLog, out of stack today) on tables above some row-count
  threshold, keeping `pg_stats` only for tables below it.

## Real-run evidence
`tests/evals/test_sampling_eval.py` (testcontainers, real Postgres 16, zero LLM cost);
`tests/evals/reports/ws1-sampling.json` holds the exact numbers from the run that produced the
table above, plus the real end-to-end `profile_table` result
(`adr_016_real_profile_table_end_to_end`: all three columns `distinct_count_source: "pg_stats"`,
`distinct_count` exactly matching the planted true value). Unit tests in
`tests/unit/analyzer/test_profiling.py` (pure, no database) cover the estimator-selection logic
itself (fresh-and-present -> `pg_stats`; stale or absent -> `sampled_raw` fallback; not
approximate -> `exact_scan`) and `estimate_distinct_from_pg_stats`'s positive/negative
conversion. `tests/unit/db_gateway/test_validator.py`'s corpus covers the new validator exception
(allowed: the two safe queries; rejected: an unsafe column, a join with a customer table).
