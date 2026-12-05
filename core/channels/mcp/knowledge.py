"""Shared "load this connection's knowledge map, or `None` if it has never been analyzed" helper
(SPEC-013's endpoint-creation path and SPEC-017's draft path both need the exact same graceful
fallback that `core/channels/mcp/generator.py` is already written to handle)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from core.analyzer.models import KnowledgeItem
from core.builder.knowledge_map import KnowledgeMap, build_knowledge_map
from core.common.tenancy import tenant_select


async def load_knowledge_map(
    session: AsyncSession, connection_id: str, snapshot_id: str | None
) -> KnowledgeMap | None:
    items_result = await session.execute(
        tenant_select(KnowledgeItem).where(KnowledgeItem.connection_id == connection_id)
    )
    items = items_result.scalars().all()
    if not items:
        return None
    return build_knowledge_map(connection_id, snapshot_id, items)


__all__ = ["load_knowledge_map"]
