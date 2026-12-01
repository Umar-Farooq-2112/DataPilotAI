"""Health, readiness and system info routes (R6): GET /healthz, /readyz, /v1/system/info.

`GET /v1/system/status` (SPEC-014 R7) additionally calls `core.db_gateway.gateway` directly for
the practice-copies count, the same sanctioned API-layer exception `apps.api.routes.connections`
already uses (`.importlinter`'s psycopg contract's `ignore_imports`); `core.observability.
system_status` itself must never import `core.db_gateway` (see that module's docstring).
"""

import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import require_admin, tenant_db_session
from core.common.db import get_engine
from core.common.redis import get_redis
from core.common.settings import get_settings
from core.db_gateway.gateway import list_practice_databases
from core.observability.system_status import SystemStatusOut, get_system_status

router = APIRouter()

APP_NAME = "datapilot"
APP_VERSION = "0.1.0"


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ready", "degraded"]
    checks: dict[str, str]


class SystemInfo(BaseModel):
    name: str
    version: str
    git_sha: str
    env: str


@router.get("/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/readyz", response_model=ReadyResponse)
async def readyz(response: Response) -> ReadyResponse:
    checks: dict[str, str] = {}

    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception:
        checks["postgres"] = "unreachable"

    try:
        await get_redis().ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "unreachable"

    if all(value == "ok" for value in checks.values()):
        return ReadyResponse(status="ready", checks=checks)
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(status="degraded", checks=checks)


@router.get("/v1/system/info", response_model=SystemInfo)
async def system_info() -> SystemInfo:
    settings = get_settings()
    return SystemInfo(
        name=APP_NAME,
        version=APP_VERSION,
        git_sha=os.environ.get("GIT_SHA", "unknown"),
        env=settings.app_env,
    )


@router.get(
    "/v1/system/status",
    response_model=SystemStatusOut,
    dependencies=[Depends(require_admin)],
)
async def system_status(
    session: Annotated[AsyncSession, Depends(tenant_db_session)],
) -> SystemStatusOut:
    settings = get_settings()
    try:
        practice_copies = len(await list_practice_databases(settings))
    except Exception:  # noqa: BLE001 - the practice admin DB being unreachable must not 500 this
        practice_copies = 0
    return await get_system_status(
        session, get_redis(), practice_copies=practice_copies, settings=settings
    )
