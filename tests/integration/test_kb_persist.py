"""Integration tests for `persist_knowledge_map` (SPEC-008 R9) against a real, migrated Postgres:
carry-over matching and the re-run-on-an-unchanged-schema path, which a unit test can't exercise
since it depends on the real `knowledge_items` unique constraint.
"""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from testcontainers.community.postgres import PostgresContainer

from core.analyzer.models import KnowledgeItem, SchemaSnapshot
from core.analyzer.persist import CandidateItem, persist_knowledge_map
from core.common.ids import new_id
from core.common.models import Project, Tenant
from core.common.tenancy import tenant_context, tenant_select
from core.connectors.models import Connection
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


async def _seed_connection(session: AsyncSession, *, tenant_id: str) -> str:
    session.add(Tenant(id=tenant_id, name="PersistCo"))
    await session.flush()
    project_id = new_id("prj")
    session.add(Project(id=project_id, tenant_id=tenant_id, name="Default"))
    await session.flush()
    connection_id = new_id("conn")
    session.add(
        Connection(
            id=connection_id,
            tenant_id=tenant_id,
            project_id=project_id,
            name="demo",
            engine="postgres",
            host="sample-db",
            port=5432,
            database="demo",
            read_secret_ref="secret://demo/read",
        )
    )
    await session.commit()
    return connection_id


def _rule_candidate(violations: int, support: int = 1000) -> CandidateItem:
    return CandidateItem(
        kind="rule",
        subject="public.refunds:range:amount:abc123",
        title="refunds.amount is never negative",
        body={
            "table": "public.refunds",
            "type": "range",
            "columns": ["amount"],
            "soft": violations > 0,
        },
        evidence={
            "support": support,
            "violations": violations,
            "violation_rate": violations / support,
            "sample_violations": [{"id": 1, "amount": -50}] if violations else [],
            "checked_at": datetime.now(UTC).isoformat(),
        },
        confidence=0.99,
        violation_rate=violations / support,
        support=support,
    )


async def test_rerunning_analysis_on_the_same_snapshot_does_not_collide(
    migrated_async_engine: AsyncEngine,
) -> None:
    """Reproduces a real bug (found live end to end re-running analysis on an unchanged
    connection): `kb_snapshot` reuses the existing `schema_snapshots` row - same `snapshot_id` -
    whenever the schema hash hasn't changed, so persisting a second run's items for that same
    `snapshot_id` must replace the first run's rows rather than colliding on
    `knowledge_items`'s `(connection_id, kind, subject, snapshot_id)` unique constraint."""
    session_factory = async_sessionmaker(migrated_async_engine)
    tenant_id = new_id("ten")
    async with session_factory() as session:
        connection_id = await _seed_connection(session, tenant_id=tenant_id)

    with tenant_context(tenant_id):
        async with session_factory() as session:
            snapshot_id = new_id("snap")
            session.add(
                SchemaSnapshot(
                    id=snapshot_id,
                    tenant_id=tenant_id,
                    connection_id=connection_id,
                    content_hash="h1",
                    snapshot={},
                )
            )
            await session.commit()

        # First run: clean, no violations.
        async with session_factory() as session:
            await persist_knowledge_map(
                session,
                connection_id=connection_id,
                snapshot_id=snapshot_id,
                candidates=[_rule_candidate(violations=0)],
            )
            await session.commit()

        # Second run against the SAME snapshot_id (schema unchanged) - now with a real violation
        # and its sample row, exactly SPEC-008 R7's row-level evidence.
        async with session_factory() as session:
            await persist_knowledge_map(
                session,
                connection_id=connection_id,
                snapshot_id=snapshot_id,
                candidates=[_rule_candidate(violations=1)],
            )
            await session.commit()

        async with session_factory() as session:
            rows = (
                (
                    await session.execute(
                        tenant_select(KnowledgeItem).where(
                            KnowledgeItem.connection_id == connection_id,
                            KnowledgeItem.snapshot_id == snapshot_id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(rows) == 1  # the stale first-run row was replaced, not duplicated
            assert rows[0].evidence["violations"] == 1
            assert rows[0].evidence["sample_violations"] == [{"id": 1, "amount": -50}]


async def test_a_users_decision_on_an_item_survives_a_same_snapshot_rerun(
    migrated_async_engine: AsyncEngine,
) -> None:
    """The delete-and-replace re-run path must still carry over a human's confirm/reject (R9) -
    it must not look like "this subject is new" just because its row was replaced."""
    session_factory = async_sessionmaker(migrated_async_engine)
    tenant_id = new_id("ten")
    async with session_factory() as session:
        connection_id = await _seed_connection(session, tenant_id=tenant_id)

    with tenant_context(tenant_id):
        async with session_factory() as session:
            snapshot_id = new_id("snap")
            session.add(
                SchemaSnapshot(
                    id=snapshot_id,
                    tenant_id=tenant_id,
                    connection_id=connection_id,
                    content_hash="h1",
                    snapshot={},
                )
            )
            await session.commit()

        async with session_factory() as session:
            await persist_knowledge_map(
                session,
                connection_id=connection_id,
                snapshot_id=snapshot_id,
                candidates=[_rule_candidate(violations=0)],
            )
            await session.commit()

        # A human confirms the rule via the UI (what PATCH /v1/knowledge-items/{id} does).
        async with session_factory() as session:
            row = (
                (
                    await session.execute(
                        tenant_select(KnowledgeItem).where(
                            KnowledgeItem.connection_id == connection_id,
                            KnowledgeItem.snapshot_id == snapshot_id,
                        )
                    )
                )
                .scalars()
                .one()
            )
            row.status = "confirmed"
            row.decided_by = "usr_test"
            row.decided_at = datetime.now(UTC)
            await session.commit()

        # Re-run on the unchanged schema: evidence is identical, so the decision must carry over.
        async with session_factory() as session:
            await persist_knowledge_map(
                session,
                connection_id=connection_id,
                snapshot_id=snapshot_id,
                candidates=[_rule_candidate(violations=0)],
            )
            await session.commit()

        async with session_factory() as session:
            row = (
                (
                    await session.execute(
                        tenant_select(KnowledgeItem).where(
                            KnowledgeItem.connection_id == connection_id,
                            KnowledgeItem.snapshot_id == snapshot_id,
                        )
                    )
                )
                .scalars()
                .one()
            )
            assert row.status == "confirmed"
            assert row.decided_by == "usr_test"
