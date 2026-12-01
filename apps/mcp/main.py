"""Uvicorn entrypoint for the mcp process: `uvicorn apps.mcp.main:app` (SPEC-013 R5).

MCP SDK: `mcp` 2.3.0 (`mcp_types` 2.3.0), transport: Streamable HTTP, served at
`/mcp/{endpoint_id}` per `docs/architecture/mcp.md`. Per-endpoint dynamic tool catalogs rule out
the SDK's single static `FastMCP`/`Server.streamable_http_app()` convenience path (one process,
one fixed tool set); instead one `Server` + `StreamableHTTPSessionManager` is built per endpoint
and cached (`apps/mcp/dispatch.py`), mounted under one `Mount("/mcp/{endpoint_id}", ...)` route so
Starlette's own path-param extraction supplies the endpoint id.
"""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel
from starlette.routing import Mount

from apps.mcp.dispatch import mcp_endpoint_app
from core.common.settings import get_settings
from core.observability import otel_setup
from core.observability.logging import configure_logging

configure_logging(get_settings().log_level)
otel_setup.configure(get_settings())


class HealthResponse(BaseModel):
    status: Literal["ok"]


def create_app() -> FastAPI:
    app = FastAPI(title="Datapilot AI MCP")
    app.router.routes.append(Mount("/mcp/{endpoint_id}", app=mcp_endpoint_app))

    @app.get("/healthz", response_model=HealthResponse)
    async def healthz() -> HealthResponse:
        return HealthResponse(status="ok")

    return app


app = create_app()
