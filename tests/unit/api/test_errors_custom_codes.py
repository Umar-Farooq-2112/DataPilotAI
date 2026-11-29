"""`api_error()` lets a route raise an error code that doesn't follow 1:1 from the HTTP status
(SPEC-003 R4: `invalid_credentials` and `csrf_failed`), and carry extra headers (`Retry-After`)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from apps.api.errors import api_error, http_exception_handler


def _make_app() -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)

    @app.get("/boom-csrf")
    def boom_csrf() -> None:
        raise api_error(403, "csrf_failed", "Missing or invalid CSRF token.")

    @app.get("/boom-rate-limited")
    def boom_rate_limited() -> None:
        raise api_error(
            429, "rate_limited", "Too many login attempts.", headers={"Retry-After": "42"}
        )

    return app


def test_custom_code_overrides_the_default_status_mapping() -> None:
    client = TestClient(_make_app())
    resp = client.get("/boom-csrf")
    assert resp.status_code == 403
    body = resp.json()
    assert body["error"]["code"] == "csrf_failed"
    assert body["error"]["message"] == "Missing or invalid CSRF token."
    assert "request_id" in body["error"]


def test_custom_headers_are_preserved() -> None:
    client = TestClient(_make_app())
    resp = client.get("/boom-rate-limited")
    assert resp.status_code == 429
    assert resp.headers["Retry-After"] == "42"
    assert resp.json()["error"]["code"] == "rate_limited"
