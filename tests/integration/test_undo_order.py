# ruff: noqa: F811
"""SPEC-022 R13: undoing a step is refused while a later step of the same run still has
un-undone writes (covers cascading FKs that would silently remove later rows)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.common.ids import new_id
from core.common.models import Project
from core.common.tenancy import tenant_context
from core.connectors.models import Connection
from core.db_gateway.models import UndoLogEntry
from core.engine.models import Run, Step
from core.undo.service import UndoOrderConflict, check_undo_order
from tests.integration.test_engine_runtime import pg_url, session_factory, tenant_id  # noqa: F401


async def _seed(
    session: AsyncSession, tenant: str, statuses: list[str], *, other_run_status: str | None = None
) -> list[str]:
    """One run with a step per status (created 1s apart); optionally a second run's later step."""
    project = Project(id=new_id("prj"), tenant_id=tenant, name="p")
    session.add(project)
    await session.flush()
    conn = Connection(
        id=new_id("conn"),
        tenant_id=tenant,
        project_id=project.id,
        name="c",
        engine="postgres",
        host="h",
        port=5432,
        database="d",
        read_secret_ref="r",
    )
    session.add(conn)
    run = Run(id=new_id("run"), tenant_id=tenant, kind="tool", mode="live", trigger_type="manual")
    other = Run(id=new_id("run"), tenant_id=tenant, kind="tool", mode="live", trigger_type="manual")
    session.add_all([run, other])
    await session.flush()
    base = datetime.now(UTC)
    ids: list[str] = []
    plan = [(run.id, s) for s in statuses]
    if other_run_status:
        plan.append((other.id, other_run_status))
    for i, (run_id, status) in enumerate(plan):
        step = Step(
            id=new_id("stp"),
            tenant_id=tenant,
            run_id=run_id,
            node_id=f"write_{i}",
            node_type="db_write",
            status="succeeded",
            created_at=base + timedelta(seconds=i),
        )
        session.add(step)
        await session.flush()
        session.add(
            UndoLogEntry(
                id=new_id("und"),
                tenant_id=tenant,
                step_id=step.id,
                connection_id=conn.id,
                table_name="t",
                primary_key={"id": i},
                before=None,
                after={"id": i},
                applied_at=base,
                undo_status=status,
            )
        )
        ids.append(step.id)
    await session.commit()
    return ids


async def test_blocked_by_later_unundone_step(
    session_factory: async_sessionmaker[AsyncSession],
    tenant_id: str,
) -> None:
    with tenant_context(tenant_id):
        async with session_factory() as s:
            first, second = await _seed(s, tenant_id, ["none", "none"])
            with pytest.raises(UndoOrderConflict) as exc:
                await check_undo_order(s, first)
            assert exc.value.blocking_step_id == second
            await check_undo_order(s, second)  # the latest step is always allowed


async def test_allowed_when_later_step_already_undone(
    session_factory: async_sessionmaker[AsyncSession],
    tenant_id: str,
) -> None:
    with tenant_context(tenant_id):
        async with session_factory() as s:
            first, _ = await _seed(s, tenant_id, ["none", "undone"])
            await check_undo_order(s, first)


async def test_other_run_does_not_block(
    session_factory: async_sessionmaker[AsyncSession],
    tenant_id: str,
) -> None:
    with tenant_context(tenant_id):
        async with session_factory() as s:
            first, _ = await _seed(s, tenant_id, ["none"], other_run_status="none")
            await check_undo_order(s, first)
