"""Auth endpoints (SPEC-003 R3): POST /v1/auth/login, POST /v1/auth/logout, GET /v1/auth/me."""

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select

from apps.api.deps import SESSION_COOKIE_NAME, AuthenticatedUser, require_admin
from apps.api.errors import api_error
from core.common.db import session_scope
from core.common.models import User
from core.common.passwords import verify_password, verify_password_dummy
from core.common.rate_limit import blocked_retry_after, clear, record_failure
from core.common.redis import get_redis
from core.common.sessions import create_session, delete_session
from core.common.settings import get_settings

router = APIRouter(prefix="/v1/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: str
    email: str
    role: str
    tenant_id: str


class LoginResponse(BaseModel):
    user: UserOut
    csrf_token: str


class MeResponse(BaseModel):
    id: str
    email: str
    role: str
    tenant_id: str
    csrf_token: str


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _cookie_secure(app_env: str, cookie_secure: bool | None) -> bool:
    return cookie_secure if cookie_secure is not None else app_env == "prod"


@router.post("/login", response_model=LoginResponse)
async def login(payload: LoginRequest, request: Request, response: Response) -> LoginResponse:
    settings = get_settings()
    redis_client = get_redis()
    ip = _client_ip(request)

    retry_after = await blocked_retry_after(
        redis_client, email=payload.email, ip=ip, max_attempts=settings.login_max_attempts
    )
    if retry_after is not None:
        raise api_error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "rate_limited",
            "Too many login attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    # This is the one query in the codebase that looks a user up by email rather than through
    # `tenant_select`: establishing *which* tenant a request belongs to is exactly what login does,
    # so no tenant context can exist yet. v1 has exactly one tenant (SPEC-002 R7), so this is safe;
    # a future multi-tenant login would need a second identifier (subdomain, org slug) to scope it.
    normalized_email = payload.email.strip().lower()
    async with session_scope() as db:
        stmt = select(User).where(func.lower(User.email) == normalized_email)
        user = (await db.execute(stmt)).scalar_one_or_none()

        if user is None:
            verify_password_dummy(payload.password)
            await record_failure(redis_client, email=payload.email, ip=ip)
            raise api_error(
                status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Incorrect email or password."
            )

        if not verify_password(user.password_hash, payload.password):
            await record_failure(redis_client, email=payload.email, ip=ip)
            raise api_error(
                status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Incorrect email or password."
            )

        user_id, tenant_id, email, role = user.id, user.tenant_id, user.email, user.role

    await clear(redis_client, email=payload.email, ip=ip)
    session_id, csrf_token = await create_session(
        redis_client,
        user_id=user_id,
        tenant_id=tenant_id,
        email=email,
        role=role,
        ttl_hours=settings.session_ttl_hours,
    )
    response.set_cookie(
        SESSION_COOKIE_NAME,
        session_id,
        httponly=True,
        samesite="lax",
        path="/",
        secure=_cookie_secure(settings.app_env, settings.cookie_secure),
    )
    return LoginResponse(
        user=UserOut(id=user_id, email=email, role=role, tenant_id=tenant_id),
        csrf_token=csrf_token,
    )


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_admin)]
)
async def logout(request: Request, response: Response) -> Response:
    session_id = request.cookies.get(SESSION_COOKIE_NAME)
    if session_id is not None:
        await delete_session(get_redis(), session_id)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=MeResponse)
async def me(user: AuthenticatedUser = Depends(require_admin)) -> MeResponse:
    return MeResponse(
        id=user.id, email=user.email, role=user.role, tenant_id=user.tenant_id, csrf_token=user.csrf
    )
