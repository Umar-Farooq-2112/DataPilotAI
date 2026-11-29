"""R17/AC18: engine overhead per step (time between a node returning and the next step starting,
excluding node execution time itself) has p95 under 10ms in the nightly job; CI asserts a looser
25ms bound (`PERF_P95_MS_BOUND` env var controls which; the nightly job sets it to 10).

Uses a chain of `_test_sleep(seconds=0)` no-op nodes (R18) against real testcontainers Postgres, so
the measured time is materialization + claim + attempt bookkeeping, not any real node work.
"""

from __future__ import annotations

import os
import statistics
import subprocess
import sys
import time
from collections.abc import Iterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from core.common.db import get_engine, get_session_factory
from core.common.secrets import get_secrets_store
from core.common.settings import get_settings
from core.common.tenancy import tenant_context
from core.engine.models import Run
from core.engine.runner import claim_step, execute_claimed_step
from core.engine.service import start_run
from core.llm_gateway.testing import use_fake_gateway
from tests.conftest import DEFAULT_ENV

STEP_COUNT = int(os.environ.get("PERF_STEP_COUNT", "200"))
P95_MS_BOUND = float(os.environ.get("PERF_P95_MS_BOUND", "25"))  # CI default; nightly sets 10
WORKER_ID = "perf_worker"


def _chain_definition(length: int) -> dict[str, object]:
    nodes = [
        {"id": f"n{i}", "type": "_test_sleep", "version": 1, "config": {"seconds": 0}}
        for i in range(length)
    ]
    edges = [{"from": f"n{i}", "to": f"n{i + 1}"} for i in range(length - 1)]
    return {
        "schema_version": 1,
        "name": "perf-chain",
        "trigger": {"type": "manual", "config": {}},
        "nodes": nodes,
        "edges": edges,
    }


@pytest.fixture(scope="module")
def pg_url() -> Iterator[str]:
    with PostgresContainer(
        "postgres:16-alpine", username="datapilot", password="datapilot", dbname="datapilot"
    ) as postgres:
        url = postgres.get_connection_url().replace("psycopg2", "psycopg")
        env = dict(os.environ)
        env.update(DEFAULT_ENV)
        env["DATABASE_URL"] = url
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True)
        yield url


@pytest.fixture
def session_factory(
    pg_url: str, monkeypatch: pytest.MonkeyPatch
) -> async_sessionmaker[AsyncSession]:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("DATABASE_URL", pg_url)
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()
    return get_session_factory()


async def test_engine_overhead_per_step_p95(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from core.common.ids import new_id
    from core.common.models import Tenant

    async with session_factory() as session:
        tenant_id = new_id("ten")
        session.add(Tenant(id=tenant_id, name="Perf"))
        await session.commit()

    settings = get_settings()
    fake = use_fake_gateway()
    secrets_store = get_secrets_store()
    definition = _chain_definition(STEP_COUNT)

    with tenant_context(tenant_id):
        async with session_factory() as session:
            run = await start_run(
                session,
                kind="tool",
                definition=definition,
                mode="live",
                trigger="manual",
                input={},
            )

        samples_ms: list[float] = []
        claimed = 0
        while claimed < STEP_COUNT:
            start = time.perf_counter()
            async with session_factory() as session:
                step_id = await claim_step(session, worker_id=WORKER_ID, lease_seconds=30)
            if step_id is None:
                continue  # materialization of the next step hadn't committed yet; retry
            await execute_claimed_step(
                session_factory,
                step_id=step_id,
                worker_id=WORKER_ID,
                settings=settings,
                llm_gateway=fake.gateway,
                secrets_store=secrets_store,
            )
            elapsed_ms = (time.perf_counter() - start) * 1000
            samples_ms.append(elapsed_ms)
            claimed += 1

        async with session_factory() as session:
            final_run = await session.get(Run, run.id)
            assert final_run is not None
            assert final_run.status == "succeeded"

    samples_ms.sort()
    p95_index = max(0, int(len(samples_ms) * 0.95) - 1)
    p95_ms = samples_ms[p95_index]
    print(
        f"\nengine overhead per step: n={len(samples_ms)} "
        f"p50={statistics.median(samples_ms):.2f}ms p95={p95_ms:.2f}ms "
        f"max={max(samples_ms):.2f}ms (bound={P95_MS_BOUND}ms)"
    )
    assert p95_ms < P95_MS_BOUND, (
        f"p95 engine overhead {p95_ms:.2f}ms exceeds the {P95_MS_BOUND}ms bound"
    )
