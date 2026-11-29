"""Unit tests for the `require_admin` dependency (CSRF + presence of an authenticated session),
exercised directly against a duck-typed stub request rather than a full app, since the session
itself is loaded upstream by `SessionMiddleware` onto `request.state.session`."""

from typing import Any

import pytest
from starlette.exceptions import HTTPException

from apps.api.deps import require_admin
from core.common.sessions import SessionData


class _StubState:
    def __init__(self, session: SessionData | None) -> None:
        self.session = session


class _StubRequest:
    def __init__(
        self,
        *,
        session: SessionData | None,
        method: str = "GET",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.state = _StubState(session)
        self.method = method
        self.headers = headers or {}


def _session(csrf: str = "the-csrf-token") -> SessionData:
    return SessionData(
        user_id="usr_1",
        tenant_id="ten_1",
        email="a@example.com",
        role="admin",
        csrf=csrf,
        created_at=0.0,
    )


async def _first(agen: Any) -> Any:
    return await agen.__anext__()


async def test_raises_401_when_no_session() -> None:
    request = _StubRequest(session=None)
    with pytest.raises(HTTPException) as exc_info:
        await _first(require_admin(request))  # type: ignore[arg-type]
    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == {"code": "unauthenticated", "message": "Sign in to continue."}


async def test_get_requires_no_csrf_token() -> None:
    request = _StubRequest(session=_session(), method="GET")
    user = await _first(require_admin(request))  # type: ignore[arg-type]
    assert user.id == "usr_1"
    assert user.tenant_id == "ten_1"


async def test_post_without_csrf_header_is_forbidden() -> None:
    request = _StubRequest(session=_session(), method="POST")
    with pytest.raises(HTTPException) as exc_info:
        await _first(require_admin(request))  # type: ignore[arg-type]
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == {
        "code": "csrf_failed",
        "message": "Missing or invalid CSRF token.",
    }


async def test_post_with_wrong_csrf_header_is_forbidden() -> None:
    request = _StubRequest(
        session=_session(), method="POST", headers={"X-CSRF-Token": "wrong-token"}
    )
    with pytest.raises(HTTPException):
        await _first(require_admin(request))  # type: ignore[arg-type]


async def test_post_with_correct_csrf_header_succeeds() -> None:
    request = _StubRequest(
        session=_session(csrf="right-token"),
        method="POST",
        headers={"X-CSRF-Token": "right-token"},
    )
    user = await _first(require_admin(request))  # type: ignore[arg-type]
    assert user.csrf == "right-token"
