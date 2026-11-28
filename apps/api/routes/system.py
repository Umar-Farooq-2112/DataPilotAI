"""Health, readiness and system info routes (R6): GET /healthz, /readyz, /v1/system/info."""

import os
from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy import text

from core.common.db import get_engine
from core.common.redis import get_redis
from core.common.settings import get_settings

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
