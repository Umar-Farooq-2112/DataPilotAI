"""Shared FastAPI dependencies.

`require_admin` (SPEC-003 R4): authentication + CSRF for protected `/v1` routes. Reused by every
later spec's routers. It reads the session the `SessionMiddleware` (see `apps/api/middleware.py`)
already loaded onto `request.state.session`, so it never talks to Redis itself; the middleware is
what actually makes requests tenant-scoped (`current_tenant_id`) and attaches `user_id` to log
lines, for *every* request, not just ones that reach this dependency.

`get_db_session`/`tenant_db_session` (SPEC-005): a tenant-scoped platform DB session. v1 has
exactly one tenant and one admin user (`docs/product/scope-v1.md`); `tenant_db_session` resolves
the (only) tenant and sets the tenancy context (`core.common.tenancy`) for the duration of the
request, for routes that need a session alongside `require_admin`.

`current_tenant_id` (SPEC-004): the same single-tenant resolution as `tenant_db_session`, for
routes (like `core/llm_gateway`'s) that need the tenant id itself rather than a DB session.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.errors import api_error
from core.common.db import get_session_factory
from core.common.models import Tenant
from core.common.sessions import SessionData
from core.common.settings import get_settings
from core.common.tenancy import tenant_context

SESSION_COOKIE_NAME = "dp_session"
CSRF_HEADER_NAME = "X-CSRF-Token"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

DEFAULT_ACTOR = "system:api"


@dataclass(frozen=True)
class AuthenticatedUser:
    id: str
    email: str
    role: str
    tenant_id: str
    csrf: str


def _unauthenticated() -> Exception:
    return api_error(401, "unauthenticated", "Sign in to continue.")


def _csrf_failed() -> Exception:
    return api_error(403, "csrf_failed", "Missing or invalid CSRF token.")


async def require_admin(request: Request) -> AsyncIterator[AuthenticatedUser]:
    session: SessionData | None = getattr(request.state, "session", None)
    if session is None:
        raise _unauthenticated()
    if request.method in _UNSAFE_METHODS and request.headers.get(CSRF_HEADER_NAME) != session.csrf:
        raise _csrf_failed()
    yield AuthenticatedUser(
        id=session.user_id,
        email=session.email,
        role=session.role,
        tenant_id=session.tenant_id,
        csrf=session.csrf,
    )


async def require_not_mcp_only_mode() -> None:
    """When `settings.mcp_only_mode` is set, the agent/workflow/suggestion/notification subsystem is
    turned off (runs and approvals stay on, so MCP writes can be approved):
    its routes 404 rather than just being hidden in the web UI, so the product is actually
    scoped down, not merely presented that way."""
    if get_settings().mcp_only_mode:
        raise api_error(404, "not_found", "Not found.")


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
