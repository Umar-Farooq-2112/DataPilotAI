"""WS5 eval (RESEARCH_PLAN.md section 2; `docs/research/primers/WS5-trends.md` "Scope note"):
plants a known month-over-month growth pattern into a real Postgres table and confirms
`compute_trends` reports it correctly - the single "evaluate once on planted trends" check the
plan specifies for this deliberately minimal, non-research-contribution workstream. Deterministic,
no LLM calls, no eval budget spent. Needs Docker (testcontainers), same pattern as
`tests/evals/test_rule_mining.py`.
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

from core.analyzer import trends
from core.analyzer.queries import BoundedQueryBuilder
from core.common.settings import get_settings
from core.connectors.base import Limits, ResultSet
from core.connectors.postgres.connector import PostgresConnectionConfig, PostgresConnector
from core.connectors.postgres.pool import PoolRegistry
from core.db_gateway.validator import validate_sql
from tests.conftest import DEFAULT_ENV

ADMIN_USER = "dp_admin"
ADMIN_PASSWORD = "admin-pw"
DB_NAME = "trends_eval"

MONTH_MINUS_2_COUNT = 10
MONTH_MINUS_1_COUNT = 15
EXPECTED_GROWTH_PCT = (MONTH_MINUS_1_COUNT - MONTH_MINUS_2_COUNT) / MONTH_MINUS_2_COUNT * 100.0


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


async def _plant_data(container: PostgresContainer) -> None:
    host, port = _host_port(container)
    conn = await psycopg.AsyncConnection.connect(
        host=host, port=port, dbname=DB_NAME, user=ADMIN_USER, password=ADMIN_PASSWORD
    )
    async with conn.cursor() as cur:
        await cur.execute("CREATE ROLE dp_reader LOGIN PASSWORD 'reader-pw'")
        await cur.execute(
            """
            CREATE TABLE events (
                id serial PRIMARY KEY,
                created_at timestamptz NOT NULL,
                status text NOT NULL,
                amount numeric(10, 2) NOT NULL
            )
            """
        )
        for _ in range(MONTH_MINUS_2_COUNT):
            await cur.execute(
                "INSERT INTO events (created_at, status, amount) VALUES "
                "(date_trunc('month', now() - interval '2 months') + interval '3 days', "
                "'a', 100.00)"
            )
        for _ in range(MONTH_MINUS_1_COUNT):
            await cur.execute(
                "INSERT INTO events (created_at, status, amount) VALUES "
                "(date_trunc('month', now() - interval '1 month') + interval '3 days', "
                "'b', 200.00)"
            )
        await cur.execute("GRANT USAGE ON SCHEMA public TO dp_reader")
        await cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO dp_reader")
        await cur.execute("ANALYZE")
    await conn.commit()
    await conn.close()


@pytest.fixture(scope="module")
def data_ready(postgres_container: PostgresContainer) -> PostgresContainer:
    asyncio.run(_plant_data(postgres_container))
    return postgres_container


@pytest.fixture
def db_env(
    data_ready: PostgresContainer, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PostgresContainer]:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()
    yield data_ready
    get_settings.cache_clear()


@pytest.fixture
async def registry() -> AsyncIterator[PoolRegistry]:
    reg = PoolRegistry()
    yield reg
    await reg.close_all()


class _Executor:
    """A `core.analyzer.queries.QueryExecutor` wired directly to a `PostgresConnector` (test-only;
    same pattern as `tests/evals/test_rule_mining.py`)."""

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


async def test_compute_trends_reports_a_planted_growth_pattern(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    host, port = _host_port(db_env)
    config = PostgresConnectionConfig(
        connection_id="conn_trends_eval",
        host=host,
        port=port,
        dbname=DB_NAME,
        ssl_mode="disable",
        read_user="dp_reader",
        read_password="reader-pw",
    )
    connector = PostgresConnector(config, registry=registry)
    snapshot = await connector.introspect()
    settings = get_settings()
    executor = _Executor(connector, snapshot.allowed_tables)
    builder = BoundedQueryBuilder(executor=executor, settings=settings)

    result = await trends.compute_trends(
        builder,
        table="public.events",
        timestamp_column="created_at",
        estimated_rows=MONTH_MINUS_2_COUNT + MONTH_MINUS_1_COUNT,
        money_column="amount",
        categorical_columns=["status"],
    )

    assert [p.value for p in result.monthly_counts[-2:]] == [
        float(MONTH_MINUS_2_COUNT),
        float(MONTH_MINUS_1_COUNT),
    ]
    assert result.growth_month_over_month_pct == pytest.approx(EXPECTED_GROWTH_PCT)
    # no planted rows in the last 4 weeks: the weekly series can't support a ratio either.
    assert result.growth_week_over_week_pct is None

    share_by_value = {p.value: p.share for p in result.top_values["status"]}
    total = MONTH_MINUS_2_COUNT + MONTH_MINUS_1_COUNT
    assert share_by_value["a"] == pytest.approx(MONTH_MINUS_2_COUNT / total)
    assert share_by_value["b"] == pytest.approx(MONTH_MINUS_1_COUNT / total)

    measured_money_total = sum(p.value for p in result.monthly_money_sum)
    assert measured_money_total == pytest.approx(
        MONTH_MINUS_2_COUNT * 100.0 + MONTH_MINUS_1_COUNT * 200.0
    )

    report = {
        "table": "public.events",
        "planted": {
            "month_minus_2_count": MONTH_MINUS_2_COUNT,
            "month_minus_1_count": MONTH_MINUS_1_COUNT,
            "expected_growth_month_over_month_pct": EXPECTED_GROWTH_PCT,
        },
        "measured": {
            "growth_month_over_month_pct": result.growth_month_over_month_pct,
            "growth_week_over_week_pct": result.growth_week_over_week_pct,
            "monthly_counts": [p.model_dump() for p in result.monthly_counts],
            "top_values": {
                k: [v.model_dump() for v in vs] for k, vs in result.top_values.items()
            },
            "monthly_money_total": measured_money_total,
        },
        "result": "pass",
    }
    report_path = Path("tests/evals/reports/ws5-trends.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(  # noqa: ASYNC240 (one-time report write, nothing else is running)
        json.dumps(report, indent=2, default=str), encoding="utf-8"
    )
