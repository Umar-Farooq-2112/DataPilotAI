"""`ensure_defaults()`: creates the default tenant and project if none exist (R7). Idempotent.

Run via `make bootstrap` after `make migrate`. The admin user is created in SPEC-003, not here.
"""

import asyncio

from sqlalchemy import select

from core.common.db import get_session_factory
from core.common.ids import new_id
from core.common.models import Project, Tenant

DEFAULT_NAME = "Default"


async def ensure_defaults() -> None:
    session_factory = get_session_factory()
    async with session_factory() as session:
        tenant = (await session.execute(select(Tenant).limit(1))).scalars().first()
        if tenant is None:
            tenant = Tenant(id=new_id("ten"), name=DEFAULT_NAME)
            session.add(tenant)
            await session.flush()

        project = (
            (await session.execute(select(Project).where(Project.tenant_id == tenant.id).limit(1)))
            .scalars()
            .first()
        )
        if project is None:
            session.add(Project(id=new_id("prj"), tenant_id=tenant.id, name=DEFAULT_NAME))

        await session.commit()


def main() -> None:
    asyncio.run(ensure_defaults())


if __name__ == "__main__":
    main()
