"""FastAPI application factory for the api process."""

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from apps.api.errors import (
    ApiError,
    api_error_handler,
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from apps.api.middleware import RequestIdMiddleware
from apps.api.routes import connections, system
from apps.api.routes.system import APP_VERSION


def create_app() -> FastAPI:
    app = FastAPI(
        title="Datapilot AI API",
        description="Agent infrastructure for SQL databases: connect, build, practice, run.",
        version=APP_VERSION,
    )
    app.add_middleware(RequestIdMiddleware)
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.include_router(system.router)
    app.include_router(connections.router)
    return app
