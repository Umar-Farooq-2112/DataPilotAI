"""The `email` channel (SPEC-010 R2): deterministic `Message-ID`, security modes, send failures
surfaced as a failed `SendResult` rather than a raised exception."""

from __future__ import annotations

from typing import Any

import aiosmtplib
import pytest

from core.notifications.base import Notification
from core.notifications.email import EmailChannel, ResolvedEmailConfig


@pytest.fixture
def config() -> ResolvedEmailConfig:
    return ResolvedEmailConfig(
        host="mailpit", port=1025, from_address="datapilot@localhost", security="none"
    )


async def test_message_id_is_deterministic_from_idem_key(
    monkeypatch: pytest.MonkeyPatch, config: ResolvedEmailConfig
) -> None:
    captured: dict[str, Any] = {}

    async def fake_send(message: Any, **kwargs: Any) -> tuple[dict[str, Any], str]:
        captured["message"] = message
        captured["kwargs"] = kwargs
        return {}, "OK"

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    channel = EmailChannel(config, to=["a@example.com"])
    result = await channel.send(
        Notification(title="Hi", message="Body", link="/runs/run_1"), "idem_abc"
    )

    assert result.ok is True
    assert captured["message"]["Message-ID"] == "<idem_abc@datapilot.local>"
    assert captured["message"]["Subject"] == "Hi"
    assert captured["kwargs"]["hostname"] == "mailpit"

    # a retry with the same idem_key produces the identical Message-ID (no distinct message).
    await channel.send(Notification(title="Hi", message="Body"), "idem_abc")
    assert captured["message"]["Message-ID"] == "<idem_abc@datapilot.local>"


async def test_run_id_sets_x_datapilot_run_header(
    monkeypatch: pytest.MonkeyPatch, config: ResolvedEmailConfig
) -> None:
    captured: dict[str, Any] = {}

    async def fake_send(message: Any, **kwargs: Any) -> tuple[dict[str, Any], str]:
        captured["message"] = message
        return {}, "OK"

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    channel = EmailChannel(config, to=["a@example.com"])
    await channel.send(Notification(title="t", message="m", run_id="run_42"), "idem_1")
    assert captured["message"]["X-Datapilot-Run"] == "run_42"


async def test_smtp_failure_is_a_failed_send_result_not_an_exception(
    monkeypatch: pytest.MonkeyPatch, config: ResolvedEmailConfig
) -> None:
    async def fake_send(message: Any, **kwargs: Any) -> tuple[dict[str, Any], str]:
        raise aiosmtplib.SMTPConnectError("connection refused")

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    channel = EmailChannel(config, to=["a@example.com"])
    result = await channel.send(Notification(title="t", message="m"), "idem_2")
    assert result.ok is False
    assert result.detail is not None
