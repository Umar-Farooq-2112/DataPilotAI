"""SPEC-018 R3 (AC1, AC2, AC5's auto-trigger half): `maybe_auto_analyze` starts an analysis only
after a `ready` test, with the flag on, on a connection that has never been analyzed."""

from typing import Any

import pytest

from core.analyzer import trigger
from tests.unit.analyzer.conftest import make_settings


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake_start_run(session: Any, **kwargs: Any) -> Any:
        calls.append({"start_run": kwargs})
        return type("FakeRun", (), {"id": "run_1"})()

    async def fake_audit(session: Any, **kwargs: Any) -> None:
        calls.append({"audit": kwargs})

    monkeypatch.setattr(trigger.engine_service, "start_run", fake_start_run)
    monkeypatch.setattr(trigger, "record_audit", fake_audit)
    monkeypatch.setattr(trigger, "get_settings", lambda: make_settings())
    return calls


def _latest(monkeypatch: pytest.MonkeyPatch, status: str | None) -> None:
    async def fake(session: Any, connection_id: str) -> str | None:
        return status

    monkeypatch.setattr(trigger, "latest_analysis_status", fake)


async def test_first_successful_test_starts_an_analysis(
    monkeypatch: pytest.MonkeyPatch, started: list[dict[str, Any]]
) -> None:
    _latest(monkeypatch, None)

    run = await trigger.maybe_auto_analyze(None, "conn_1", "ready")  # type: ignore[arg-type]

    assert run is not None
    start = started[0]["start_run"]
    assert start["kind"] == "analysis"
    assert start["input"] == {"connection_id": "conn_1"}
    assert start["subject"] == ("connection", "conn_1")
    audit = started[1]["audit"]
    assert audit["action"] == "connection.analyze"
    assert audit["actor"] == "system:auto_analyze"


@pytest.mark.parametrize("status", ["queued", "running", "succeeded", "failed", "cancelled"])
async def test_already_analyzed_connection_is_not_reanalyzed(
    monkeypatch: pytest.MonkeyPatch, started: list[dict[str, Any]], status: str
) -> None:
    _latest(monkeypatch, status)

    assert await trigger.maybe_auto_analyze(None, "conn_1", "ready") is None  # type: ignore[arg-type]
    assert started == []


async def test_failed_test_never_triggers(
    monkeypatch: pytest.MonkeyPatch, started: list[dict[str, Any]]
) -> None:
    _latest(monkeypatch, None)

    assert await trigger.maybe_auto_analyze(None, "conn_1", "failed") is None  # type: ignore[arg-type]
    assert started == []


async def test_flag_off_never_triggers(
    monkeypatch: pytest.MonkeyPatch, started: list[dict[str, Any]]
) -> None:
    _latest(monkeypatch, None)
    monkeypatch.setattr(
        trigger, "get_settings", lambda: make_settings(require_connection_analysis=False)
    )

    assert await trigger.maybe_auto_analyze(None, "conn_1", "ready") is None  # type: ignore[arg-type]
    assert started == []
