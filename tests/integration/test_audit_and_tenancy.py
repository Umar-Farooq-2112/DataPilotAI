"""Integration tests for record_audit (AC11) and tenant_select (AC12)."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from testcontainers.community.postgres import PostgresContainer

from core.common.audit import record_audit
from core.common.ids import new_id
from core.common.models import AuditLog, Tenant
from core.common.tenancy import NoTenantContext, tenant_context, tenant_select
from core.llm_gateway.models import LlmProvider
from tests.conftest import DEFAULT_ENV


@pytest.fixture
async def migrated_async_engine() -> AsyncIterator[AsyncEngine]:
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
        engine = create_async_engine(url)
        try:
            yield engine
        finally:
            await engine.dispose()


async def test_record_audit_rolled_back_leaves_no_row(
    migrated_async_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(migrated_async_engine)
    tenant_id = new_id("ten")
    async with session_factory() as session:
        session.add(Tenant(id=tenant_id, name="RollbackCo"))
        await session.commit()

    with tenant_context(tenant_id):
        async with session_factory() as session:
            await record_audit(
                session,
                actor="system:test",
                action="test_action",
                subject_type="x",
                subject_id="1",
                details={},
            )
            await session.flush()
            await session.rollback()

    async with session_factory() as session:
        result = await session.execute(select(AuditLog).where(AuditLog.tenant_id == tenant_id))
        assert result.first() is None


async def test_record_audit_masks_sensitive_details(migrated_async_engine: AsyncEngine) -> None:
    session_factory = async_sessionmaker(migrated_async_engine)
    tenant_id = new_id("ten")
    async with session_factory() as session:
        session.add(Tenant(id=tenant_id, name="AuditCo"))
        await session.commit()

    with tenant_context(tenant_id):
        async with session_factory() as session:
            await record_audit(
                session,
                actor="user:u1",
                action="update",
                subject_type="connection",
                subject_id="c1",
                details={"password": "x", "nested": {"api_key": "y"}},
            )
            await session.commit()

    async with session_factory() as session:
        row = (
            await session.execute(select(AuditLog).where(AuditLog.tenant_id == tenant_id))
        ).scalar_one()
        assert row.details == {"password": "***", "nested": {"api_key": "***"}}


async def test_tenant_select_isolates_rows_between_tenants(
    migrated_async_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(migrated_async_engine)
    tenant_a = new_id("ten")
    tenant_b = new_id("ten")
    async with session_factory() as session:
        session.add(Tenant(id=tenant_a, name="A"))
        session.add(Tenant(id=tenant_b, name="B"))
        session.add(LlmProvider(id=new_id("llm"), tenant_id=tenant_a, name="openai", kind="openai"))
        session.add(LlmProvider(id=new_id("llm"), tenant_id=tenant_b, name="openai", kind="openai"))
        await session.commit()

    with tenant_context(tenant_a):
        stmt = tenant_select(LlmProvider)
    async with session_factory() as session:
        rows = (await session.execute(stmt)).scalars().all()
    assert len(rows) == 1
    assert rows[0].tenant_id == tenant_a

    with pytest.raises(NoTenantContext):
        tenant_select(LlmProvider)
