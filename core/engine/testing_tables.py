"""`test_effects` (R18): the table `_test_effect` writes through `ctx.side_effect`, used by
`tests/chaos` to assert the side effect happened exactly once per run."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Text, UniqueConstraint, select
from sqlalchemy.orm import Mapped, mapped_column

from core.common.db import get_session_factory
from core.common.ids import new_id
from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin
from core.common.tenancy import get_tenant_id


class TestEffectRow(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "test_effects"
    __table_args__ = (UniqueConstraint("run_id", "fingerprint"),)

    run_id: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False)


async def record_test_effect(run_id: str, fingerprint: str) -> dict[str, Any]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        session.add(
            TestEffectRow(
                id=new_id("se"),
                tenant_id=get_tenant_id(),
                run_id=run_id,
                fingerprint=fingerprint,
            )
        )
        await session.commit()
    return {"ran": True}


async def test_effect_exists(run_id: str, fingerprint: str) -> bool:
    """Lookup for `_test_effect`'s `reconcile` callback (WS8's fault-injection matrix, boundary
    (b)): mirrors a real node's reconciler (e.g. `db_write`'s, which checks the target row's own
    state) by checking this test effect's own row instead of blindly re-running or failing."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        result = await session.execute(
            select(TestEffectRow).where(
                TestEffectRow.run_id == run_id, TestEffectRow.fingerprint == fingerprint
            )
        )
        return result.scalars().first() is not None


__all__ = ["TestEffectRow", "record_test_effect", "test_effect_exists"]
