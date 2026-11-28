"""`make bootstrap` run twice stays at exactly one tenant and one project named Default (AC13)."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from testcontainers.community.postgres import PostgresContainer

from core.common.bootstrap import DEFAULT_NAME, ensure_defaults
from core.common.db import get_engine, get_session_factory
from core.common.models import Project, Tenant
from core.common.settings import get_settings
from tests.conftest import DEFAULT_ENV


@pytest.fixture
async def migrated_db(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncEngine]:
    with PostgresContainer(
        "postgres:16-alpine", username="datapilot", password="datapilot", dbname="datapilot"
    ) as postgres:
        url = postgres.get_connection_url().replace("psycopg2", "psycopg")
        env = dict(os.environ)
        env.update(DEFAULT_ENV)
        env["DATABASE_URL"] = url
        subprocess.run(  # noqa: ASYNC221 (one-time fixture setup, nothing else is running)
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )

        for key, value in DEFAULT_ENV.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("DATABASE_URL", url)
        get_settings.cache_clear()
        get_engine.cache_clear()
        get_session_factory.cache_clear()

        engine = create_async_engine(url)
        try:
            yield engine
        finally:
            await engine.dispose()
            get_settings.cache_clear()
            get_engine.cache_clear()
            get_session_factory.cache_clear()


async def test_bootstrap_twice_creates_exactly_one_tenant_and_project(
    migrated_db: AsyncEngine,
) -> None:
    await ensure_defaults()
    await ensure_defaults()

    session_factory = async_sessionmaker(migrated_db)
    async with session_factory() as session:
        tenants = (await session.execute(select(Tenant))).scalars().all()
        projects = (await session.execute(select(Project))).scalars().all()

    assert len(tenants) == 1
    assert tenants[0].name == DEFAULT_NAME
    assert len(projects) == 1
    assert projects[0].name == DEFAULT_NAME
    assert projects[0].tenant_id == tenants[0].id
