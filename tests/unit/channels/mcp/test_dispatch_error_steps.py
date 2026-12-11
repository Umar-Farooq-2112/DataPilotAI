"""SPEC-022: a blocked/failed multi-statement call tells the MCP client which statements applied."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from apps.mcp import dispatch
from core.channels.mcp.execute import ToolCallOutcome, WriteStepResult
from core.channels.mcp.tool_spec import ToolSpec


@pytest.fixture(autouse=True)
def _env(base_env: None) -> None:
    return None


async def _call(monkeypatch: pytest.MonkeyPatch, outcome: ToolCallOutcome) -> Any:
    tool = ToolSpec(name="t", description="d", kind="write", sql="UPDATE public.a SET b = 1")
    dispatch._CACHE["ep_1"] = SimpleNamespace(tools=(tool,))  # type: ignore[assignment]
    endpoint = SimpleNamespace(tenant_id="ten_1", scope={}, connection_id="conn_1")
    session = MagicMock()
    session.get = AsyncMock(return_value=endpoint)
    session.commit = AsyncMock()

    @asynccontextmanager
    async def _slot(*_a: Any, **_k: Any) -> AsyncIterator[None]:
        yield

    monkeypatch.setattr(dispatch, "get_session_factory", lambda: lambda: _ctx(session))
    monkeypatch.setattr(dispatch, "get_redis", lambda: object())
    monkeypatch.setattr(dispatch, "get_secrets_store", lambda: object())
    monkeypatch.setattr(dispatch, "check_rate_limit", AsyncMock())
    monkeypatch.setattr(dispatch, "concurrency_slot", _slot)
    monkeypatch.setattr(dispatch, "get_connection", AsyncMock())
    monkeypatch.setattr(dispatch, "record_call", AsyncMock(return_value=SimpleNamespace(id="c")))
    monkeypatch.setattr(dispatch, "enqueue_deliveries", AsyncMock())
    monkeypatch.setattr(dispatch.mcp_execute, "dispatch_tool_call", AsyncMock(return_value=outcome))
    try:
        return await dispatch._handle_call("ep_1", "t", {})
    finally:
        dispatch._CACHE.clear()


@asynccontextmanager
async def _ctx(session: Any) -> AsyncIterator[Any]:
    yield session


async def test_blocked_call_includes_applied_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    steps = (
        WriteStepResult(index=1, node_id="write_1", status="applied", affected_rows=1),
        WriteStepResult(index=2, node_id="write_2", status="failed", affected_rows=None),
    )
    result = await _call(
        monkeypatch,
        ToolCallOutcome(status="error", error_code="step_failed", message="boom", steps=steps),
    )
    assert result.is_error
    assert result.structured_content["error_code"] == "step_failed"
    assert [s["status"] for s in result.structured_content["steps"]] == ["applied", "failed"]


async def test_blocked_call_without_steps_has_only_error_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _call(monkeypatch, ToolCallOutcome(status="blocked", error_code="x"))
    assert result.structured_content == {"error_code": "x"}
