"""Shared FastAPI dependencies for `apps/api` routes.

**`require_admin` is a placeholder.** SPEC-004 depends on SPEC-003 for the real single-admin
session (`POST /v1/auth/login`, a session cookie, `require_admin`), which is being built in
parallel and had not landed in this worktree's history at implementation time. Per the v1 scope
(single admin, single tenant), this stand-in allows every request through unconditionally; it
exists so every `/v1/llm/*` route can already declare its real dependency name and nothing has to
change at the call site when SPEC-003's implementation replaces this function's body. Tracked by
SPEC-003; do not remove this note until that replacement lands.
"""

from collections.abc import AsyncIterator

from sqlalchemy import select

from core.common.db import get_session_factory
from core.common.models import Tenant
from core.common.tenancy import tenant_context


async def require_admin() -> None:
    """Placeholder until SPEC-003 lands real auth (see module docstring)."""
    return None


async def current_tenant_id() -> AsyncIterator[str]:
    """v1 is single-tenant (docs/product/scope-v1.md): resolves and enters the context of the
    one bootstrapped tenant for the duration of the request."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        tenant = (await session.execute(select(Tenant).limit(1))).scalars().first()
    if tenant is None:
        raise RuntimeError("no tenant exists; run `make bootstrap` first")
    with tenant_context(tenant.id):
        yield tenant.id
