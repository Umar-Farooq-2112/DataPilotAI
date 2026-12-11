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
from apps.api.middleware import RequestIdMiddleware, SessionMiddleware, TracingMiddleware
from apps.api.routes import (
    agents,
    approvals,
    auth,
    budgets,
    connections,
    costs,
    knowledge_map,
    llm,
    mcp_endpoints,
    notification_channels,
    notifications,
    practice,
    projects,
    runs,
    suggestions,
    system,
    undo,
    workflows,
)
from apps.api.routes.system import APP_VERSION


def create_app() -> FastAPI:
    """Pure factory, deliberately not calling `get_settings()`/`otel_setup.configure()` itself:
    `tools/docs_check/_openapi.py` calls this with no environment configured at all, to regenerate
    `docs/api/openapi.yaml` (`make openapi`). The real OTel SDK wiring happens once, in
    `apps.api.main` (the actual ASGI entrypoint), not here."""
    app = FastAPI(
        title="Datapilot AI API",
        description="Agent infrastructure for SQL databases: connect, build, practice, run.",
        version=APP_VERSION,
    )
    # The first `add_middleware` call ends up outermost, so RequestIdMiddleware's request_id is
    # already set by the time SessionMiddleware runs, and the request id still shows up in any log
    # line SessionMiddleware (or anything it wraps) emits.
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(SessionMiddleware)
    app.add_middleware(TracingMiddleware)
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.include_router(system.router)
    app.include_router(auth.router)
    app.include_router(connections.router)
    app.include_router(projects.router)
    app.include_router(llm.router)
    app.include_router(workflows.router)
    app.include_router(agents.router)
    app.include_router(runs.router)
    app.include_router(knowledge_map.router)
    app.include_router(suggestions.router)
    app.include_router(approvals.router)
    app.include_router(undo.router)
    app.include_router(notification_channels.router)
    app.include_router(notifications.router)
    app.include_router(practice.router)
    app.include_router(mcp_endpoints.router)
    app.include_router(costs.router)
    app.include_router(budgets.router)
    return app
