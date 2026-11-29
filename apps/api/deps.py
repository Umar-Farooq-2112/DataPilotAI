"""Shared FastAPI dependencies: a tenant-scoped platform DB session.

v1 has exactly one tenant and one admin user (`docs/product/scope-v1.md`); proper session-based
auth and `require_admin` land with SPEC-003. Until then, routes that need a session use
`Depends(tenant_db_session)`, which resolves the (only) tenant and sets the tenancy context
(`core.common.tenancy`) for the duration of the request.
"""

from collections.abc import AsyncIterator

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.db import get_session_factory
from core.common.models import Tenant
from core.common.tenancy import tenant_context

DEFAULT_ACTOR = "system:api"


async def get_db_session() -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def tenant_db_session() -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(select(Tenant.id).limit(1))
        tenant_id = result.scalar_one_or_none()
        if tenant_id is None:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "no tenant configured; run `make bootstrap`",
            )
        with tenant_context(tenant_id):
            yield session
            await session.commit()
