"""The `require_admin` dependency (SPEC-003 R4): authentication + CSRF for protected `/v1` routes.

Reused by every later spec's routers. It reads the session the `SessionMiddleware` (see
`apps/api/middleware.py`) already loaded onto `request.state.session`, so it never talks to Redis
itself; the middleware is what actually makes requests tenant-scoped (`current_tenant_id`) and
attaches `user_id` to log lines, for *every* request, not just ones that reach this dependency.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import Request

from apps.api.errors import api_error
from core.common.sessions import SessionData

SESSION_COOKIE_NAME = "dp_session"
CSRF_HEADER_NAME = "X-CSRF-Token"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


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
