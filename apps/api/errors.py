"""The JSON error envelope and exception handlers, matching docs/api/README.md."""

from typing import Any

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from core.observability.logging import request_id_var


class ErrorDetail(BaseModel):
    field: str
    issue: str


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail] = []
    request_id: str


class ErrorEnvelope(BaseModel):
    error: ErrorBody


_STATUS_TO_CODE: dict[int, str] = {
    status.HTTP_400_BAD_REQUEST: "validation_failed",
    status.HTTP_401_UNAUTHORIZED: "unauthenticated",
    status.HTTP_403_FORBIDDEN: "forbidden",
    status.HTTP_404_NOT_FOUND: "not_found",
    status.HTTP_409_CONFLICT: "conflict",
    status.HTTP_422_UNPROCESSABLE_CONTENT: "policy_blocked",
    status.HTTP_429_TOO_MANY_REQUESTS: "rate_limited",
    status.HTTP_502_BAD_GATEWAY: "upstream_unavailable",
    status.HTTP_500_INTERNAL_SERVER_ERROR: "internal_error",
}


def build_envelope(
    code: str, message: str, details: list[ErrorDetail] | None = None
) -> dict[str, Any]:
    return ErrorEnvelope(
        error=ErrorBody(
            code=code,
            message=message,
            details=details or [],
            request_id=request_id_var.get() or "unknown",
        )
    ).model_dump()


async def validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    details = [
        ErrorDetail(
            field=".".join(str(part) for part in error["loc"] if part != "body"),
            issue=error["msg"],
        )
        for error in exc.errors()
    ]
    body = build_envelope("validation_failed", "Request validation failed.", details)
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=body)


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _STATUS_TO_CODE.get(exc.status_code, "internal_error")
    message = exc.detail if isinstance(exc.detail, str) else "Request failed."
    body = build_envelope(code, message)
    return JSONResponse(status_code=exc.status_code, content=body)


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    body = build_envelope("internal_error", "An unexpected error occurred.")
    return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content=body)


class ApiError(Exception):
    """A typed API error carrying its own `code` (SPEC-005: several endpoints need a code more
    specific than the generic per-status one in `_STATUS_TO_CODE`, e.g. `host_not_allowed` or
    `query_too_expensive`, both under `422`)."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: list[ErrorDetail] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or []
        super().__init__(message)


async def api_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    body = build_envelope(exc.code, exc.message, exc.details)
    return JSONResponse(status_code=exc.status_code, content=body)
