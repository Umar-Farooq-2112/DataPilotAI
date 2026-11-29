"""Upserting and enabling/disabling an agent's `triggers` row (R11/R16): publish upserts it,
pause disables it, resume re-enables it with `next_fire_at` in the future.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.ids import new_id
from core.common.tenancy import get_tenant_id
from core.triggers.models import Trigger


def compute_next_fire_at(
    trigger_type: str, config: dict[str, Any], *, after: datetime
) -> datetime | None:
    if trigger_type != "schedule":
        return None
    cron = config["cron"]
    timezone = ZoneInfo(config.get("timezone", "UTC"))
    local_after = after.astimezone(timezone)
    itr = croniter(cron, local_after)
    next_local: datetime = itr.get_next(datetime)
    result: datetime = next_local.astimezone(UTC)
    return result


async def get_trigger_for_agent(session: AsyncSession, agent_id: str) -> Trigger | None:
    result = await session.execute(select(Trigger).where(Trigger.agent_id == agent_id))
    return result.scalars().first()


async def upsert_trigger_for_agent(
    session: AsyncSession, *, agent_id: str, trigger_type: str, config: dict[str, Any]
) -> Trigger:
    trigger = await get_trigger_for_agent(session, agent_id)
    next_fire_at = compute_next_fire_at(trigger_type, config, after=datetime.now(UTC))
    if trigger is None:
        trigger = Trigger(
            id=new_id("trg"),
            tenant_id=get_tenant_id(),
            agent_id=agent_id,
            type=trigger_type,
            config=config,
            next_fire_at=next_fire_at,
            enabled=True,
        )
        session.add(trigger)
    else:
        trigger.type = trigger_type
        trigger.config = config
        trigger.next_fire_at = next_fire_at
        trigger.enabled = True
    await session.flush()
    return trigger


async def disable_trigger(session: AsyncSession, agent_id: str) -> None:
    trigger = await get_trigger_for_agent(session, agent_id)
    if trigger is not None:
        trigger.enabled = False


async def enable_trigger(session: AsyncSession, agent_id: str) -> None:
    trigger = await get_trigger_for_agent(session, agent_id)
    if trigger is not None:
        trigger.enabled = True
        trigger.next_fire_at = compute_next_fire_at(
            trigger.type, trigger.config, after=datetime.now(UTC)
        )


__all__ = [
    "compute_next_fire_at",
    "get_trigger_for_agent",
    "upsert_trigger_for_agent",
    "disable_trigger",
    "enable_trigger",
]
