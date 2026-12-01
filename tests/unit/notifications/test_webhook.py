"""The `webhook` channel (SPEC-010 R3): signing, SSRF protection, retry/backoff rules."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest
import respx

from core.common.netguard import HostNotAllowed
from core.common.tenancy import tenant_context
from core.notifications import webhook as webhook_module
from core.notifications.base import Notification
from core.notifications.formatters import GenericFormatter
from core.notifications.webhook import ResolvedWebhookConfig, WebhookChannel, _sign


@pytest.fixture(autouse=True)
def _tenant(base_env: None) -> Iterator[None]:
    with tenant_context("ten_test"):
        yield None


def test_generic_formatter_shape() -> None:
    msg = Notification(
        title="t", message="m", severity="warning", run_id="run_1", link="/runs/run_1"
    )
    body = GenericFormatter().format(
        msg, event_id="ntf_1", created_at=datetime(2026, 1, 1, tzinfo=UTC), tenant_id="ten_1"
    )
    assert body == {
        "id": "ntf_1",
        "type": "datapilot.notification",
        "created_at": "2026-01-01T00:00:00+00:00",
        "tenant_id": "ten_1",
        "agent_id": None,
        "run_id": "run_1",
        "title": "t",
        "message": "m",
        "severity": "warning",
        "link": "/runs/run_1",
    }


def test_sign_is_deterministic_hmac_sha256() -> None:
    body = b'{"a":1}'
    expected = hmac.new(b"my-secret", body, hashlib.sha256).hexdigest()
    assert _sign("my-secret", body) == expected
    # deterministic: same inputs, same signature every time.
    assert _sign("my-secret", body) == _sign("my-secret", body)


async def test_host_not_allowed_returns_a_failed_send_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _raise(host: str, port: int) -> str:
        raise HostNotAllowed(f"blocked: {host}")

    monkeypatch.setattr(webhook_module, "resolve_and_validate_host", _raise)
    channel = WebhookChannel(ResolvedWebhookConfig(url="http://169.254.169.254/hook", secret="s"))
    result = await channel.send(Notification(title="t", message="m"), "idem_1")
    assert result.ok is False
    assert result.detail is not None and "host_not_allowed" in result.detail


@pytest.fixture
def pinned_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _resolve(host: str, port: int) -> str:
        return "127.0.0.1"

    monkeypatch.setattr(webhook_module, "resolve_and_validate_host", _resolve)


@respx.mock
async def test_retries_three_times_on_500_then_fails(pinned_loopback: None) -> None:
    route = respx.post(url__regex=r"https://127.0.0.1/hook").mock(
        return_value=httpx.Response(500, text="boom")
    )
    channel = WebhookChannel(ResolvedWebhookConfig(url="https://example.test/hook", secret="s"))
    result = await channel.send(Notification(title="t", message="m"), "idem_2")
    assert result.ok is False
    assert route.call_count == 3


@respx.mock
async def test_succeeds_after_one_retry(pinned_loopback: None) -> None:
    route = respx.post(url__regex=r"https://127.0.0.1/hook").mock(
        side_effect=[httpx.Response(500), httpx.Response(200)]
    )
    channel = WebhookChannel(ResolvedWebhookConfig(url="https://example.test/hook", secret="s"))
    result = await channel.send(Notification(title="t", message="m"), "idem_3")
    assert result.ok is True
    assert route.call_count == 2


@respx.mock
async def test_4xx_is_never_retried(pinned_loopback: None) -> None:
    route = respx.post(url__regex=r"https://127.0.0.1/hook").mock(
        return_value=httpx.Response(400, text="bad request")
    )
    channel = WebhookChannel(ResolvedWebhookConfig(url="https://example.test/hook", secret="s"))
    result = await channel.send(Notification(title="t", message="m"), "idem_4")
    assert result.ok is False
    assert route.call_count == 1


@respx.mock
async def test_request_carries_signature_idempotency_and_timestamp_headers(
    pinned_loopback: None,
) -> None:
    route = respx.post(url__regex=r"https://127.0.0.1/hook").mock(return_value=httpx.Response(200))
    channel = WebhookChannel(
        ResolvedWebhookConfig(url="https://example.test/hook", secret="topsecret")
    )
    await channel.send(Notification(title="t", message="m"), "idem_5")

    assert route.call_count == 1
    sent = route.calls.last.request
    assert sent.headers["Idempotency-Key"] == "idem_5"
    assert sent.headers["User-Agent"] == "datapilot"
    assert sent.headers["X-Datapilot-Signature"].startswith("sha256=")
    body = sent.content
    expected_sig = f"sha256={_sign('topsecret', body)}"
    assert sent.headers["X-Datapilot-Signature"] == expected_sig
    assert json.loads(body)["type"] == "datapilot.notification"
