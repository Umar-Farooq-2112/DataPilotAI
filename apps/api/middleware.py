"""Request-id middleware: reads or creates X-Request-Id and carries it through logs and errors.

Also the session middleware (SPEC-003 R4): loads the session named by the `dp_session` cookie (if
any) onto `request.state.session`, and for its duration sets the tenant context
(`core.common.tenancy.current_tenant_id`) and the `user_id` log field, clearing both afterwards.
`require_admin` (`apps/api/deps.py`) is what turns a missing/invalid session into a 401, and a
missing/wrong CSRF token into a 403, for the routes that declare it as a dependency.
"""

import uuid
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from apps.api.deps import SESSION_COOKIE_NAME
from core.common.redis import get_redis
from core.common.sessions import get_session
from core.common.settings import get_settings
from core.common.tenancy import tenant_context
from core.observability.logging import log_context, request_id_var

REQUEST_ID_HEADER = "X-Request-Id"


def new_request_id() -> str:
    return f"req_{uuid.uuid4().hex}"


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or new_request_id()
        token = request_id_var.set(request_id)
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response


class SessionMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        session_id = request.cookies.get(SESSION_COOKIE_NAME)
        session = None
        if session_id is not None:
            settings = get_settings()
            session = await get_session(
                get_redis(), session_id, ttl_hours=settings.session_ttl_hours
            )
        request.state.session = session

        if session is None:
            return await call_next(request)
        with (
            tenant_context(session.tenant_id),
            log_context(user_id=session.user_id, tenant_id=session.tenant_id),
        ):
            return await call_next(request)
