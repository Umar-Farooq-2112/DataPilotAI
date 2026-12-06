"""The `webhook` channel (R3): a generic signed `POST`, with SSRF protection (`core/common/
netguard.py`) and 3 attempts of retry with backoff on timeouts, connection errors and 5xx (never on
4xx)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from core.common.ids import new_id
from core.common.netguard import HostNotAllowed, resolve_and_validate_host
from core.common.settings import get_settings
from core.common.tenancy import get_tenant_id
from core.notifications.base import Notification, SendResult, register_channel
from core.notifications.formatters import get_formatter

_BACKOFF_SECONDS = (1.0, 2.0, 4.0)
_MAX_ATTEMPTS = 3


class WebhookChannelConfig(BaseModel):
    """The *stored* shape (`notification_channels.config` for `type='webhook'`): `secret_ref` is a
    secret reference (the HMAC key), resolved only at send time. `headers` values may themselves be
    secret references; `service.py` resolves them the same way."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1)
    secret_ref: str = Field(min_length=1)
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = Field(default=10, gt=0, le=120)


class ResolvedWebhookConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    secret: str
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = 10


def _default_port(scheme: str) -> int:
    return 443 if scheme == "https" else 80


async def _validate_url(url: str) -> tuple[str, str, int, str]:
    """Returns `(validated_ip, host, port, scheme)`. Raises `HostNotAllowed` for a blocked host, a
    non-HTTPS URL in prod, or an unsupported scheme."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise HostNotAllowed(f"unsupported scheme: {parts.scheme!r}")
    settings = get_settings()
    if settings.app_env == "prod" and parts.scheme != "https":
        raise HostNotAllowed("webhook URLs must use https in APP_ENV=prod")
    if not parts.hostname:
        raise HostNotAllowed("webhook URL has no host")
    port = parts.port or _default_port(parts.scheme)
    validated_ip = await resolve_and_validate_host(parts.hostname, port)
    return validated_ip, parts.hostname, port, parts.scheme


def _sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


async def deliver_signed_webhook(
    url: str,
    secret: str,
    body: bytes,
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float = 10,
) -> SendResult:
    """The actual signed-POST delivery (R3 of SPEC-010, reused as-is by SPEC-019's tool-call
    webhooks): validates/pins the destination through `netguard` (SSRF protection), signs `body`
    with an HMAC-SHA256 of the raw bytes, and retries up to `_MAX_ATTEMPTS` times with backoff on
    timeouts/connection errors/5xx - never on 4xx. `headers` must already carry anything the
    caller wants beyond the signing headers this function always sets
    (`Idempotency-Key` is the caller's responsibility to include)."""
    try:
        validated_ip, host, port, scheme = await _validate_url(url)
    except HostNotAllowed as exc:
        return SendResult(ok=False, detail=f"host_not_allowed: {exc}")

    all_headers = dict(headers or {})
    all_headers["X-Datapilot-Signature"] = f"sha256={_sign(secret, body)}"
    all_headers["X-Datapilot-Timestamp"] = str(int(datetime.now(UTC).timestamp()))
    all_headers["User-Agent"] = "datapilot"
    all_headers["Content-Type"] = "application/json"
    # Pin the connection to the validated IP (no later re-resolution of `host`); SNI/the Host
    # header still carry the original hostname so TLS verification and virtual hosting both work.
    pinned_url = f"{scheme}://{validated_ip}:{port}{urlsplit(url).path or '/'}"
    if urlsplit(url).query:
        pinned_url += f"?{urlsplit(url).query}"
    all_headers["Host"] = host

    last_detail = "unknown error"
    async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=False, verify=True) as client:
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                response = await client.post(
                    pinned_url, content=body, headers=all_headers, extensions={"sni_hostname": host}
                )
            except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as exc:
                last_detail = str(exc)
                if attempt < _MAX_ATTEMPTS:
                    await _sleep(attempt)
                    continue
                return SendResult(ok=False, detail=last_detail)
            if response.status_code < 300:
                return SendResult(ok=True)
            if response.status_code >= 500:
                last_detail = f"status {response.status_code}: {response.text[:200]}"
                if attempt < _MAX_ATTEMPTS:
                    await _sleep(attempt)
                    continue
                return SendResult(ok=False, detail=last_detail)
            # 4xx: never retried.
            return SendResult(
                ok=False, detail=f"status {response.status_code}: {response.text[:200]}"
            )
    return SendResult(ok=False, detail=last_detail)


class WebhookChannel:
    type = "webhook"
    config_schema = WebhookChannelConfig

    def __init__(self, config: ResolvedWebhookConfig) -> None:
        self._config = config

    async def send(self, msg: Notification, idem_key: str) -> SendResult:
        config = self._config
        formatter = get_formatter("generic")
        body_dict = formatter.format(
            msg, event_id=new_id("ntf"), created_at=datetime.now(UTC), tenant_id=get_tenant_id()
        )
        body = json.dumps(body_dict, separators=(",", ":")).encode("utf-8")
        result = await deliver_signed_webhook(
            config.url,
            config.secret,
            body,
            headers={**config.headers, "Idempotency-Key": idem_key},
            timeout_s=config.timeout_s,
        )
        if result.ok:
            return SendResult(ok=True, provider_message_id=idem_key)
        return result


async def _sleep(attempt: int) -> None:
    await asyncio.sleep(_BACKOFF_SECONDS[attempt - 1])


register_channel("webhook", WebhookChannel)

__all__ = [
    "WebhookChannelConfig",
    "ResolvedWebhookConfig",
    "WebhookChannel",
    "deliver_signed_webhook",
]
