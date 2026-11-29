"""Unit tests for `core/analyzer/queries.py` (SPEC-008 R2): pure sampling-plan and SQL-shape
logic, no database needed."""

import pytest

from core.analyzer.queries import plan_table_sampling, select_from
from core.common.settings import Settings


def _settings(**overrides: object) -> Settings:
    base = dict(
        app_env="test",
        log_level="INFO",
        database_url="postgresql+psycopg://x/x",
        redis_url="redis://x",
        s3_endpoint_url="http://x",
        s3_access_key="x",
        s3_secret_key="x",
        s3_bucket="x",
        secrets_backend="local_file",
        secrets_file="/tmp/x",
        secrets_master_key="x" * 32,
        smtp_host="x",
        smtp_port=25,
        sample_db_host="x",
        sample_db_port=5432,
        dp_reader_password="x",
        dp_writer_password="x",
    )
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_small_table_is_not_sampled() -> None:
    settings = _settings(analyzer_full_scan_max_rows=1_000_000, analyzer_sample_rows=10_000)
    plan = plan_table_sampling("public.orders", estimated_rows=5_000, settings=settings)
    assert not plan.needs_sampling
    assert not plan.approximate
    assert plan.source_sql == "public.orders"


def test_large_table_is_sampled_with_bounded_percent() -> None:
    settings = _settings(analyzer_full_scan_max_rows=1_000_000, analyzer_sample_rows=10_000)
    plan = plan_table_sampling("public.events", estimated_rows=5_000_000, settings=settings)
    assert plan.needs_sampling
    assert plan.approximate
    # p = min(100, 100 * 10_000 / 5_000_000) = 0.2
    assert plan.sample_percent == pytest.approx(0.2)
    assert "TABLESAMPLE BERNOULLI(0.2)" in plan.source_sql


def test_sample_percent_never_exceeds_100() -> None:
    settings = _settings(analyzer_full_scan_max_rows=100, analyzer_sample_rows=10_000)
    plan = plan_table_sampling("public.tiny_but_over_cap", estimated_rows=101, settings=settings)
    assert plan.needs_sampling
    assert plan.sample_percent == 100.0


def test_select_from_builds_expected_clauses() -> None:
    settings = _settings()
    plan = plan_table_sampling("public.orders", estimated_rows=100, settings=settings)
    built = select_from(
        plan,
        "status, count(*) AS n",
        where="created_at > :since",
        group_by="status",
        order_by="n DESC",
        limit=10,
        params={"since": "2020-01-01"},
    )
    assert built.sql == (
        "SELECT status, count(*) AS n FROM public.orders WHERE created_at > :since "
        "GROUP BY status ORDER BY n DESC LIMIT 10"
    )
    assert built.params == {"since": "2020-01-01"}
    assert built.approximate is False


def test_select_from_marks_sampled_queries_approximate() -> None:
    settings = _settings(analyzer_full_scan_max_rows=10, analyzer_sample_rows=5)
    plan = plan_table_sampling("public.big", estimated_rows=1_000, settings=settings)
    built = select_from(plan, "count(*)")
    assert built.approximate is True
    assert "TABLESAMPLE" in built.sql
