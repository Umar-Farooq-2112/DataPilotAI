"""`SessionMiddleware` sets the tenant context and the `user_id` log field for the duration of a
request and clears both afterwards (SPEC-003 AC9), using a fake Redis so this needs no container."""

from types import SimpleNamespace

import pytest
from starlette.requests import Request
from starlette.responses import Response

from apps.api import middleware as mw
from core.common.sessions import create_session
from core.common.tenancy import current_tenant_id
from core.observability.logging import user_id_var


class FakeRedis:
    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    async def get(self, name: str) -> str | None:
        return self._data.get(name)

    async def set(self, name: str, value: str, ex: int | None = None) -> bool:
        self._data[name] = value
        return True

    async def expire(self, name: str, seconds: int) -> bool:
        return True

    async def delete(self, name: str) -> int:
        return 1 if self._data.pop(name, None) is not None else 0


def _request(cookie_value: str | None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if cookie_value is not None:
        headers.append((b"cookie", f"dp_session={cookie_value}".encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/v1/whatever",
        "query_string": b"",
        "headers": headers,
    }
    return Request(scope)


async def test_sets_and_clears_tenant_and_user_context(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeRedis()
    session_id, _csrf = await create_session(
        client, user_id="usr_1", tenant_id="ten_1", email="a@x.com", role="admin", ttl_hours=12
    )
    monkeypatch.setattr(mw, "get_redis", lambda: client)
    monkeypatch.setattr(mw, "get_settings", lambda: SimpleNamespace(session_ttl_hours=12))

    observed: dict[str, str | None] = {}

    async def call_next(request: Request) -> Response:
        observed["tenant"] = current_tenant_id.get()
        observed["user"] = user_id_var.get()
        return Response("ok")

    middleware = mw.SessionMiddleware(app=None)  # type: ignore[arg-type]
    response = await middleware.dispatch(_request(session_id), call_next)

    assert response.status_code == 200
    assert observed["tenant"] == "ten_1"
    assert observed["user"] == "usr_1"
    assert current_tenant_id.get() is None
    assert user_id_var.get() is None


async def test_no_cookie_leaves_context_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeRedis()
    monkeypatch.setattr(mw, "get_redis", lambda: client)
    monkeypatch.setattr(mw, "get_settings", lambda: SimpleNamespace(session_ttl_hours=12))

    async def call_next(request: Request) -> Response:
        assert request.state.session is None
        assert current_tenant_id.get() is None
        return Response("ok")

    middleware = mw.SessionMiddleware(app=None)  # type: ignore[arg-type]
    await middleware.dispatch(_request(None), call_next)


async def test_invalid_session_id_leaves_context_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeRedis()
    monkeypatch.setattr(mw, "get_redis", lambda: client)
    monkeypatch.setattr(mw, "get_settings", lambda: SimpleNamespace(session_ttl_hours=12))

    async def call_next(request: Request) -> Response:
        assert request.state.session is None
        return Response("ok")

    middleware = mw.SessionMiddleware(app=None)  # type: ignore[arg-type]
    await middleware.dispatch(_request("no-such-session-id"), call_next)
