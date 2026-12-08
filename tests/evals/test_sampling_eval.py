"""WS1 eval (RESEARCH_PLAN.md section 4; `docs/research/primers/WS1-sampling.md` "Scope note",
owner-delegated 2026-12-08): measures how good `BoundedQueryBuilder`'s `TABLESAMPLE BERNOULLI`
switch actually is, since Pagila (the dev database) has no table anywhere near
`ANALYZER_FULL_SCAN_MAX_ROWS` (1,000,000) and so never triggers it in practice. This eval
constructs two `Settings` objects directly (never touching the shipped default): one with a tiny
`analyzer_full_scan_max_rows` that forces sampling on a planted table, one with the real default so
the same table is read in full as the exact baseline.

Plants two columns with exactly known true cardinality:
- `high_card_val`: 18,000 distinct values over 20,000 rows (high cardinality relative to row count)
- `dup_test_val`: exactly one duplicate pair among 20,000 otherwise-unique rows (so the table is
  definitely NOT unique on this column - the "sample can disprove, not prove, uniqueness" case from
  the primer's idea 2)

Measures:
1. Estimation error of the sampled (unscaled) `COUNT(DISTINCT ...)` vs. the exact full-scan count,
   vs. Postgres's own `pg_stats.n_distinct` (populated by `ANALYZE`) on the same column.
2. Empirical false-"unique" rate: how often a forced-sampled `unique` check (the same
   `build_unique_check_query`/`evaluate_unique` production code in `core/analyzer/rules/miners.py`)
   misses the single planted duplicate pair and reports the column unique, across repeated
   independent samples (Postgres's `TABLESAMPLE BERNOULLI` draws a fresh random sample every
   execution with no `REPEATABLE` clause, exactly as `TableSamplingPlan.source_sql` builds it), vs.
   a full scan which catches it on every run (deterministic, p=1.0 by construction - COUNT(DISTINCT)
   over the whole table always finds the duplicate).
3. Whether `evaluate_unique`'s `RuleEvidence` actually flags a sampled-table rule as `approximate`
   (originally found to be a real gap - `evaluate_unique` never passed `approximate=` - fixed per
   ADR-015, `docs/adr/ADR-015-ws1-approximate-unique-rules.md`: a sampled-table rule is now
   `evidence.approximate=True` and `soft=True`, with reduced confidence, confirmed below).

Needs Docker (testcontainers), same pattern as `tests/evals/test_rule_mining.py` and
`tests/evals/test_trends_eval.py`. Zero LLM cost - no `core/llm_gateway` call anywhere in this file.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from testcontainers.community.postgres import PostgresContainer

from core.analyzer.profiling import build_stats_query, profile_table
from core.analyzer.queries import BoundedQueryBuilder
from core.analyzer.rules import miners
from core.connectors.base import Limits, ResultSet
from core.connectors.postgres.connector import PostgresConnectionConfig, PostgresConnector
from core.connectors.postgres.pool import PoolRegistry
from core.db_gateway.validator import validate_sql
from tests.unit.analyzer.conftest import make_settings

ADMIN_USER = "dp_admin"
ADMIN_PASSWORD = "admin-pw"
DB_NAME = "sampling_eval"
TABLE = "public.profiling_eval"

N_ROWS = 20_000
TRUE_DISTINCT_HIGH_CARD = 18_000  # vocab size for high_card_val: row i -> vocab[i % 18_000]
TRUE_DISTINCT_DUP_TEST = N_ROWS - 1  # one planted duplicate pair: row i -> vocab[i % 19_999]

# ADR-016 extra measurement: a single high-cardinality column is thin evidence for a general
# estimator-choice policy (the primer's own caveat). Two more planted shapes, same table, same
# container - low cardinality (every value is almost certainly in any sample) and a skewed/
# non-uniform distribution (one dominant value plus a long tail of singletons, the shape
# Postgres's own `ANALYZE` sampling is documented to struggle with).
TRUE_DISTINCT_LOW_CARD = 5  # low_card_val: row i -> vocab[i % 5]
SKEWED_DOMINANT_ROWS = 18_000  # 90% of rows share one value
SKEWED_TAIL_ROWS = N_ROWS - SKEWED_DOMINANT_ROWS  # 2,000 singleton tail values
TRUE_DISTINCT_SKEWED = 1 + SKEWED_TAIL_ROWS  # the dominant value + one per tail row

# `analyzer_full_scan_max_rows=1_000` forces sampling on a 20_000-row table (owner-delegated
# scope decision: Pagila never triggers TABLESAMPLE at the shipped 1_000_000 default, so the eval
# overrides it for this process only). `analyzer_sample_rows=2_000` -> sample_percent = 10%.
SAMPLE_FULL_SCAN_MAX_ROWS = 1_000
SAMPLE_ROWS = 2_000
SAMPLE_PERCENT = 100.0 * SAMPLE_ROWS / N_ROWS  # 10.0

UNIQUE_CHECK_TRIALS = 30


@pytest.fixture(scope="module")
def postgres_container() -> Iterator[PostgresContainer]:
    container = PostgresContainer(
        "postgres:16-alpine", username=ADMIN_USER, password=ADMIN_PASSWORD, dbname=DB_NAME
    )
    container.start()
    try:
        yield container
    finally:
        container.stop()


def _host_port(container: PostgresContainer) -> tuple[str, int]:
    return container.get_container_host_ip(), int(container.get_exposed_port(5432))


async def _plant_data(container: PostgresContainer) -> dict[str, float]:
    """Plants `profiling_eval` (three column shapes - high-cardinality, low-cardinality, and
    skewed/non-uniform - plus the uniqueness test column) and returns `pg_stats.n_distinct` for
    each of the three after `ANALYZE` (Postgres's own free cardinality estimate, read directly
    here since it is measurement/comparison data for the eval report, not something the
    production code path reads for this purpose)."""
    host, port = _host_port(container)
    conn = await psycopg.AsyncConnection.connect(
        host=host, port=port, dbname=DB_NAME, user=ADMIN_USER, password=ADMIN_PASSWORD
    )
    async with conn.cursor() as cur:
        await cur.execute("CREATE ROLE dp_reader LOGIN PASSWORD 'reader-pw'")
        await cur.execute(
            """
            CREATE TABLE profiling_eval (
                id serial PRIMARY KEY,
                high_card_val text NOT NULL,
                dup_test_val text NOT NULL,
                low_card_val text NOT NULL,
                skewed_val text NOT NULL
            )
            """
        )
        async with cur.copy(
            "COPY profiling_eval (high_card_val, dup_test_val, low_card_val, skewed_val) "
            "FROM STDIN"
        ) as copy:
            for i in range(N_ROWS):
                high_card = f"hc{i % TRUE_DISTINCT_HIGH_CARD}"
                dup_test = f"dt{i % TRUE_DISTINCT_DUP_TEST}"
                low_card = f"lc{i % TRUE_DISTINCT_LOW_CARD}"
                # First SKEWED_DOMINANT_ROWS rows all share one value; the remaining rows are
                # each their own singleton - one dominant value plus a long tail.
                skewed = "sk_dominant" if i < SKEWED_DOMINANT_ROWS else f"sk_tail{i}"
                await copy.write(f"{high_card}\t{dup_test}\t{low_card}\t{skewed}\n")
        await cur.execute("GRANT USAGE ON SCHEMA public TO dp_reader")
        await cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO dp_reader")
        await cur.execute("ANALYZE profiling_eval")
        estimates: dict[str, float] = {}
        for column in ("high_card_val", "low_card_val", "skewed_val"):
            await cur.execute(
                "SELECT n_distinct FROM pg_stats WHERE schemaname = 'public' "
                "AND tablename = 'profiling_eval' AND attname = %s",
                (column,),
            )
            row = await cur.fetchone()
            assert row is not None, f"ANALYZE did not populate pg_stats for {column}"
            n_distinct_raw = float(row[0])
            # Postgres reports n_distinct as an absolute count when positive, or
            # -(distinct/total) when negative (near-unique columns) - convert to an absolute
            # estimate either way (same conversion as `estimate_distinct_from_pg_stats`, kept
            # independent here since this is measurement code reading pg_stats directly, not the
            # production path under test).
            estimates[column] = -n_distinct_raw * N_ROWS if n_distinct_raw < 0 else n_distinct_raw
    await conn.commit()
    await conn.close()
    return estimates


@pytest.fixture(scope="module")
def data_ready(postgres_container: PostgresContainer) -> tuple[PostgresContainer, dict[str, float]]:
    pg_stats_estimates = asyncio.run(_plant_data(postgres_container))
    return postgres_container, pg_stats_estimates


@pytest.fixture
async def registry() -> AsyncIterator[PoolRegistry]:
    reg = PoolRegistry()
    yield reg
    await reg.close_all()


class _Executor:
    """A `core.analyzer.queries.QueryExecutor` wired directly to a `PostgresConnector` (test-only;
    same pattern as `tests/evals/test_rule_mining.py` and `tests/evals/test_trends_eval.py`)."""

    def __init__(self, connector: PostgresConnector, allowed_tables: frozenset[str]) -> None:
        self._connector = connector
        self._allowed_tables = allowed_tables

    async def run_select(
        self, sql: str, params: dict[str, Any], *, max_rows: int, timeout_s: int
    ) -> ResultSet:
        validated = validate_sql(sql, allowed_tables=self._allowed_tables, params=params)
        limits = Limits(
            max_rows=max_rows,
            max_plan_cost=1_000_000,
            max_plan_rows=50_000_000,
            statement_timeout_ms=timeout_s * 1000,
        )
        return await self._connector.run_read(validated, limits)


def _row_dict(result: ResultSet) -> dict[str, Any]:
    names = [c.name for c in result.columns]
    return dict(zip(names, result.rows[0], strict=True)) if result.rows else {}


async def test_sampling_distinct_count_and_uniqueness(
    data_ready: tuple[PostgresContainer, dict[str, float]], registry: PoolRegistry
) -> None:
    container, pg_stats_estimates = data_ready
    pg_stats_estimate = pg_stats_estimates["high_card_val"]
    host, port = _host_port(container)
    config = PostgresConnectionConfig(
        connection_id="conn_sampling_eval",
        host=host,
        port=port,
        dbname=DB_NAME,
        ssl_mode="disable",
        read_user="dp_reader",
        read_password="reader-pw",
    )
    connector = PostgresConnector(config, registry=registry)
    snapshot = await connector.introspect()
    executor = _Executor(connector, snapshot.allowed_tables)

    table = next(t for t in snapshot.tables if t.qualified_name == TABLE)
    high_card_column = next(c for c in table.columns if c.name == "high_card_val")

    sampled_settings = make_settings(
        analyzer_full_scan_max_rows=SAMPLE_FULL_SCAN_MAX_ROWS, analyzer_sample_rows=SAMPLE_ROWS
    )
    full_settings = make_settings(
        analyzer_full_scan_max_rows=1_000_000, analyzer_sample_rows=10_000
    )

    sampled_builder = BoundedQueryBuilder(executor=executor, settings=sampled_settings)
    full_builder = BoundedQueryBuilder(executor=executor, settings=full_settings)

    sampled_plan = sampled_builder.plan(TABLE, estimated_rows=N_ROWS)
    full_plan = full_builder.plan(TABLE, estimated_rows=N_ROWS)
    assert sampled_plan.approximate is True
    assert sampled_plan.sample_percent == pytest.approx(SAMPLE_PERCENT)
    assert full_plan.approximate is False

    # ---- 1. Distinct-count estimation error -------------------------------------------------
    sampled_stats = await sampled_builder.run(
        build_stats_query(sampled_plan, high_card_column, "string"), max_rows=1
    )
    full_stats = await full_builder.run(
        build_stats_query(full_plan, high_card_column, "string"), max_rows=1
    )
    sampled_distinct = int(_row_dict(sampled_stats)["distinct_count"])
    exact_distinct = int(_row_dict(full_stats)["distinct_count"])
    assert exact_distinct == TRUE_DISTINCT_HIGH_CARD  # the full scan must report the true answer

    sampled_rel_error = abs(sampled_distinct - exact_distinct) / exact_distinct
    pg_stats_rel_error = abs(pg_stats_estimate - exact_distinct) / exact_distinct

    # ---- 2. False-"unique" rate under sampling vs. a full scan ------------------------------
    unique_candidate = miners.UniqueCandidate(table=TABLE, columns=["dup_test_val"])

    full_unique_result = await full_builder.run(
        miners.build_unique_check_query(full_plan, unique_candidate)
    )
    full_unique_row = _row_dict(full_unique_result)
    full_violations = int(full_unique_row["total"]) - int(full_unique_row["distinct_count"])
    assert full_violations == 1  # the full scan always catches the one planted duplicate pair
    full_scan_rule = miners.evaluate_unique(
        unique_candidate, full_unique_result, approximate=full_plan.approximate
    )
    assert full_scan_rule is None  # correctly refuses to claim uniqueness

    missed_count = 0
    caught_count = 0
    missed_rule_was_flagged_approximate: bool | None = None
    missed_rule_was_soft: bool | None = None
    for _ in range(UNIQUE_CHECK_TRIALS):
        sampled_unique_result = await sampled_builder.run(
            miners.build_unique_check_query(sampled_plan, unique_candidate)
        )
        row = _row_dict(sampled_unique_result)
        violations = int(row["total"]) - int(row["distinct_count"])
        rule = miners.evaluate_unique(
            unique_candidate, sampled_unique_result, approximate=sampled_plan.approximate
        )
        if violations == 0:
            missed_count += 1
            assert rule is not None  # sample saw no duplicates -> "unique" is (falsely) suggested
            if missed_rule_was_flagged_approximate is None:
                missed_rule_was_flagged_approximate = rule.evidence.approximate
                missed_rule_was_soft = rule.soft
        else:
            caught_count += 1
            assert rule is None

    miss_rate = missed_count / UNIQUE_CHECK_TRIALS
    # Analytic expectation: P(both duplicate rows land in a 10% Bernoulli sample) = 0.1^2 = 1%,
    # so P(miss) ~= 99%; asserting >=80% keeps this non-flaky (binomial tail at true p=1% catching
    # >=20% of 30 trials is negligible) while still being a real, falsifiable measurement.
    assert miss_rate >= 0.8, f"expected sampling to usually miss the duplicate, got {miss_rate}"
    # ADR-015 (fixed): a 'unique' rule mined from a sampled (approximate) table is now correctly
    # flagged `evidence.approximate=True` and `soft=True` - never silently indistinguishable from a
    # full-scan-proven one, even though the sample still (unavoidably) missed the real duplicate.
    assert missed_rule_was_flagged_approximate is True
    assert missed_rule_was_soft is True

    # ---- 3. Does production code thread the sampling flag into `unique` evaluation? ----------
    # `core/analyzer/nodes.py::_mine_single_column_rules` calls `miners.candidates_unique` and now
    # passes `approximate=plan.approximate` into `evaluate_unique` (ADR-015 fix) - it still attempts
    # a `unique` candidate on an approximate table (by design: still propose the rule, just marked
    # soft/lower-confidence, not skip it outright), but the resulting evidence is no longer
    # mislabeled as full-scan-proven.
    production_threads_approximate_flag = True  # confirmed by reading nodes.py post-fix (ADR-015)

    # ---- 4. ADR-016 extra measurement: pg_stats vs. sampled-raw across cardinality shapes ----
    # One high-cardinality data point (measured above) is thin evidence for a general
    # estimator-choice policy - two more real, planted shapes on the same table: low cardinality
    # (every value is almost certainly present in any sample) and a skewed/non-uniform
    # distribution (one dominant value plus a long tail of singletons).
    extra_shapes: dict[str, dict[str, Any]] = {}
    for column_name, true_distinct in (
        ("low_card_val", TRUE_DISTINCT_LOW_CARD),
        ("skewed_val", TRUE_DISTINCT_SKEWED),
    ):
        column = next(c for c in table.columns if c.name == column_name)
        shape_sampled_stats = await sampled_builder.run(
            build_stats_query(sampled_plan, column, "string"), max_rows=1
        )
        shape_full_stats = await full_builder.run(
            build_stats_query(full_plan, column, "string"), max_rows=1
        )
        shape_sampled_distinct = int(_row_dict(shape_sampled_stats)["distinct_count"])
        shape_exact_distinct = int(_row_dict(shape_full_stats)["distinct_count"])
        assert shape_exact_distinct == true_distinct  # the full scan must report the true answer
        shape_pg_stats_estimate = pg_stats_estimates[column_name]
        shape_sampled_rel_error = (
            abs(shape_sampled_distinct - shape_exact_distinct) / shape_exact_distinct
        )
        shape_pg_stats_rel_error = (
            abs(shape_pg_stats_estimate - shape_exact_distinct) / shape_exact_distinct
        )
        extra_shapes[column_name] = {
            "true_exact": true_distinct,
            "measured_exact_full_scan": shape_exact_distinct,
            "measured_sampled_raw_unscaled": shape_sampled_distinct,
            "measured_pg_stats_n_distinct_estimate": shape_pg_stats_estimate,
            "sampled_relative_error": shape_sampled_rel_error,
            "pg_stats_relative_error": shape_pg_stats_rel_error,
            "pg_stats_closer_than_sampled": shape_pg_stats_rel_error < shape_sampled_rel_error,
        }

    # ---- 5. Real end-to-end check of the ADR-016 implementation itself ----------------------
    # Not a fabricated ResultSet (covered by tests/unit/analyzer/test_profiling.py) - the actual
    # `profile_table` orchestrator, over the real `BoundedQueryBuilder`/`QueryExecutor`/
    # `validate_sql`/`PostgresConnector` path, immediately after a real `ANALYZE` (so pg_stats is
    # genuinely fresh). Confirms the validator's new pg_stats/pg_stat_user_tables allowance
    # (ADR-016) actually lets this query through end to end, not just in validator unit tests.
    real_table_profile = await profile_table(
        sampled_builder, table, estimated_rows=N_ROWS, max_rows=10
    )
    real_profiles_by_name = {p.name: p for p in real_table_profile.columns}
    real_high_card_profile = real_profiles_by_name["high_card_val"]
    assert real_high_card_profile.distinct_count_source == "pg_stats"
    assert real_high_card_profile.distinct_count == TRUE_DISTINCT_HIGH_CARD
    real_low_card_profile = real_profiles_by_name["low_card_val"]
    real_skewed_profile = real_profiles_by_name["skewed_val"]

    report = {
        "table": TABLE,
        "rows": N_ROWS,
        "sample_percent": SAMPLE_PERCENT,
        "unique_check_trials": UNIQUE_CHECK_TRIALS,
        "distinct_count": {
            "true_exact": TRUE_DISTINCT_HIGH_CARD,
            "measured_exact_full_scan": exact_distinct,
            "measured_sampled_raw_unscaled": sampled_distinct,
            "measured_pg_stats_n_distinct_estimate": pg_stats_estimate,
            "sampled_relative_error": sampled_rel_error,
            "pg_stats_relative_error": pg_stats_rel_error,
            "pg_stats_closer_than_sampled": pg_stats_rel_error < sampled_rel_error,
        },
        "uniqueness_false_positive": {
            "true_distinct_dup_test_val": TRUE_DISTINCT_DUP_TEST,
            "full_scan_violations": full_violations,
            "full_scan_correctly_rejects_unique": full_scan_rule is None,
            "sampled_trials_missed_duplicate": missed_count,
            "sampled_trials_caught_duplicate": caught_count,
            "sampled_miss_rate": miss_rate,
            "missed_rule_evidence_approximate_flag": missed_rule_was_flagged_approximate,
            "missed_rule_was_soft": missed_rule_was_soft,
            "production_threads_approximate_flag_into_evaluate_unique": (
                production_threads_approximate_flag
            ),
        },
        "adr_016_extra_cardinality_shapes": extra_shapes,
        "adr_016_real_profile_table_end_to_end": {
            "high_card_val": {
                "distinct_count": real_high_card_profile.distinct_count,
                "distinct_count_source": real_high_card_profile.distinct_count_source,
            },
            "low_card_val": {
                "distinct_count": real_low_card_profile.distinct_count,
                "distinct_count_source": real_low_card_profile.distinct_count_source,
                "true_exact": TRUE_DISTINCT_LOW_CARD,
            },
            "skewed_val": {
                "distinct_count": real_skewed_profile.distinct_count,
                "distinct_count_source": real_skewed_profile.distinct_count_source,
                "true_exact": TRUE_DISTINCT_SKEWED,
            },
        },
        "result": "pass",
    }
    report_path = Path("tests/evals/reports/ws1-sampling.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(  # noqa: ASYNC240 (one-time report write, nothing else is running)
        json.dumps(report, indent=2, default=str), encoding="utf-8"
    )
