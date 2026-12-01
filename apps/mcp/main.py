"""Uvicorn entrypoint for the mcp process (R7): `uvicorn apps.mcp.main:app`. No tools yet."""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from core.common.settings import get_settings
from core.observability import otel_setup
from core.observability.logging import configure_logging

configure_logging(get_settings().log_level)
otel_setup.configure(get_settings())


class HealthResponse(BaseModel):
    status: Literal["ok"]


def create_app() -> FastAPI:
    app = FastAPI(title="Datapilot AI MCP")

    @app.get("/healthz", response_model=HealthResponse)
    async def healthz() -> HealthResponse:
        return HealthResponse(status="ok")

    return app


app = create_app()
