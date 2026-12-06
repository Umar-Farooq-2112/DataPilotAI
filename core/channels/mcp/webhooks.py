"""SPEC-019: tool-call webhooks - config storage (R1/R2), keyword body templates (R3), and
durable, worker-queued delivery (R4/R5).

Nothing here ever makes an HTTP call inline from the MCP request path: `enqueue_deliveries` only
ever inserts rows (cheap, no network), and `deliver_one` - called only from the worker - does the
actual signed POST through `core.notifications.webhook.deliver_signed_webhook`, the exact same
SSRF-protected, HMAC-signed mechanics SPEC-010's notification webhook channel already uses.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from core.channels.mcp.execute import ToolCallOutcome
from core.channels.models import ChannelEndpoint, ToolWebhookDelivery
from core.common.ids import new_id
from core.common.secrets import SecretsStore
from core.common.settings import get_settings
from core.common.tenancy import get_tenant_id
from core.engine.runner import backoff_seconds
from core.notifications.webhook import deliver_signed_webhook

TargetScope = Literal["endpoint", "tool"]

#: The keywords a `body_template` may reference (R3). `request`/`response` substitute as raw JSON
#: (so e.g. `"data": {{response}}` nests correctly); every other keyword substitutes as its
#: JSON-encoded scalar value.
KEYWORDS: tuple[str, ...] = (
    "tool_name",
    "endpoint_id",
    "status",
    "duration_ms",
    "row_count",
    "called_at",
    "request",
    "response",
)


# ---- Config (stored in `channel_endpoints.scope["webhooks"]`) --------------------------------


class ToolWebhookIn(BaseModel):
    """A webhook config as given to the API. `secret` is write-only - never stored or echoed
    back, only resolved into a secret reference (R1, mirroring `core/notifications/channels.py`'s
    existing write-only-secret pattern). Omitted on an update that only changes the URL/template/
    enabled flag -> the existing secret is kept as-is (never overwritten with a placeholder)."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1)
    secret: str | None = Field(default=None, min_length=1)
    body_template: str | None = None
    enabled: bool = True


class WebhookSecretRequired(ValueError):
    """Raised when `secret` is omitted and there is no existing webhook to keep one from."""


class ToolWebhookOut(BaseModel):
    url: str
    enabled: bool
    has_secret: bool
    body_template: str | None = None


def _secret_ref(endpoint_id: str, *, tool_name: str | None) -> str:
    # Secret refs are lowercase-only (`core/common/secrets.py`'s `_REF_RE`); ids are uppercase
    # Crockford-base32 ULIDs (`core/common/ids.py`), so this must lowercase them - exactly the
    # same fix `core/db_gateway/gateway.py`'s `_secret_ref` already applies for connections.
    endpoint_id = endpoint_id.lower()
    if tool_name is None:
        return f"secret://mcp-endpoints/{endpoint_id}/webhook"
    return f"secret://mcp-endpoints/{endpoint_id}/tools/{tool_name.lower()}/webhook"


def _webhooks_scope(endpoint: ChannelEndpoint) -> dict[str, Any]:
    return dict(endpoint.scope.get("webhooks", {}))


async def set_webhook(
    session: AsyncSession,
    secrets: SecretsStore,
    endpoint: ChannelEndpoint,
    *,
    tool_name: str | None,
    config: ToolWebhookIn,
) -> None:
    """R1/R2: stores the config (secret via the secrets store, everything else in `scope`). A
    `None` `config.secret` keeps the existing stored secret unchanged - raises
    `WebhookSecretRequired` if there is no existing webhook for this target to keep one from
    (first-time setup must provide a secret)."""
    ref = _secret_ref(endpoint.id, tool_name=tool_name)
    if config.secret is not None:
        await secrets.put(ref, config.secret)
    elif webhook_out(endpoint, tool_name=tool_name) is None:
        raise WebhookSecretRequired("a secret is required when first configuring a webhook")
    stored = {
        "url": config.url,
        "secret_ref": ref,
        "body_template": config.body_template,
        "enabled": config.enabled,
    }
    webhooks = _webhooks_scope(endpoint)
    if tool_name is None:
        webhooks["endpoint"] = stored
    else:
        tools = dict(webhooks.get("tools", {}))
        tools[tool_name] = stored
        webhooks["tools"] = tools
    scope = dict(endpoint.scope)
    scope["webhooks"] = webhooks
    endpoint.scope = scope
    await session.flush()


async def remove_webhook(
    session: AsyncSession,
    secrets: SecretsStore,
    endpoint: ChannelEndpoint,
    *,
    tool_name: str | None,
) -> None:
    webhooks = _webhooks_scope(endpoint)
    if tool_name is None:
        webhooks.pop("endpoint", None)
    else:
        tools = dict(webhooks.get("tools", {}))
        tools.pop(tool_name, None)
        webhooks["tools"] = tools
    await secrets.delete(_secret_ref(endpoint.id, tool_name=tool_name))
    scope = dict(endpoint.scope)
    scope["webhooks"] = webhooks
    endpoint.scope = scope
    await session.flush()


def webhook_out(endpoint: ChannelEndpoint, *, tool_name: str | None) -> ToolWebhookOut | None:
    webhooks = endpoint.scope.get("webhooks", {})
    stored = (
        webhooks.get("endpoint")
        if tool_name is None
        else webhooks.get("tools", {}).get(tool_name)
    )
    if stored is None:
        return None
    return ToolWebhookOut(
        url=stored["url"],
        enabled=stored.get("enabled", True),
        has_secret=True,
        body_template=stored.get("body_template"),
    )


def outcome_response_payload(outcome: ToolCallOutcome) -> dict[str, Any]:
    """The `{{response}}` keyword's value (R3) - already PII-scrubbed, since a tool's output
    columns are excluded at tool-definition time (SPEC-013 R3), never re-filtered here."""
    return {
        "status": outcome.status,
        "row_count": outcome.row_count,
        "columns": list(outcome.columns) if outcome.columns is not None else None,
        "rows": outcome.rows,
        "truncated": outcome.truncated,
        "affected_rows": outcome.affected_rows,
        "run_id": outcome.run_id,
        "approval_id": outcome.approval_id,
        "message": outcome.message,
        "error_code": outcome.error_code,
    }


# ---- Enqueue (called right after a real tool call's `record_call`, R4) -----------------------


def _keyword_values(
    *,
    tool_name: str,
    endpoint_id: str,
    status: str,
    duration_ms: int,
    row_count: int | None,
    called_at: datetime,
    request: dict[str, Any],
    response: dict[str, Any],
) -> dict[str, Any]:
    return {
        "tool_name": tool_name,
        "endpoint_id": endpoint_id,
        "status": status,
        "duration_ms": duration_ms,
        "row_count": row_count,
        "called_at": called_at.isoformat(),
        "request": request,
        "response": response,
    }


async def enqueue_deliveries(
    session: AsyncSession,
    endpoint: ChannelEndpoint,
    *,
    mcp_call_id: str,
    tool_name: str,
    status: str,
    duration_ms: int,
    row_count: int | None,
    request: dict[str, Any],
    response: dict[str, Any],
) -> None:
    """R4: inserts one delivery row per configured, enabled target (endpoint-level and/or
    tool-level) - an `INSERT` only, no network call, so this never slows down the tool response.
    The unique `(mcp_call_id, target_scope, tool_name)` constraint is the idempotency guard: a
    second call with the same `mcp_call_id` (should never happen) inserts nothing twice."""
    webhooks = endpoint.scope.get("webhooks", {})
    targets: list[tuple[TargetScope, str | None, dict[str, Any]]] = []
    endpoint_webhook = webhooks.get("endpoint")
    if endpoint_webhook and endpoint_webhook.get("enabled", True):
        targets.append(("endpoint", None, endpoint_webhook))
    tool_webhook = webhooks.get("tools", {}).get(tool_name)
    if tool_webhook and tool_webhook.get("enabled", True):
        targets.append(("tool", tool_name, tool_webhook))
    if not targets:
        return

    values = _keyword_values(
        tool_name=tool_name,
        endpoint_id=endpoint.id,
        status=status,
        duration_ms=duration_ms,
        row_count=row_count,
        called_at=datetime.now(UTC),
        request=request,
        response=response,
    )
    for target_scope, target_tool_name, stored in targets:
        session.add(
            ToolWebhookDelivery(
                id=new_id("whd"),
                tenant_id=get_tenant_id(),
                endpoint_id=endpoint.id,
                mcp_call_id=mcp_call_id,
                target_scope=target_scope,
                tool_name=target_tool_name,
                url=stored["url"],
                secret_ref=stored["secret_ref"],
                body_template_snapshot=stored.get("body_template"),
                payload=values,
            )
        )
    await session.flush()


# ---- Template rendering -------------------------------------------------------------------------


def render_payload(values: dict[str, Any], body_template: str | None) -> bytes:
    """R3: `{{request}}`/`{{response}}` substitute as raw JSON (nesting correctly inside a
    hand-written template); every other keyword substitutes as its JSON-encoded scalar. No
    template -> the full keyword payload, as one JSON object."""
    if body_template is None:
        return json.dumps(values, separators=(",", ":"), default=str).encode("utf-8")
    rendered = body_template
    for key in KEYWORDS:
        if key not in values:
            continue
        token = "{{" + key + "}}"
        encoded = json.dumps(values[key], separators=(",", ":"), default=str)
        rendered = rendered.replace(token, encoded)
    return rendered.encode("utf-8")


# ---- Worker-side delivery (R4/R5) --------------------------------------------------------------

_LEASE_SECONDS = 60


async def claim_delivery(session: AsyncSession, *, worker_id: str) -> str | None:
    """Claims one `pending` delivery whose lease (if any) has expired, mirroring
    `core/engine/runner.py`'s `claim_step` - same `FOR UPDATE SKIP LOCKED` pattern, a separate,
    much simpler queue (no DAG/run semantics needed here)."""
    result = await session.execute(
        text(
            """
            WITH next AS (
                SELECT id FROM tool_webhook_deliveries
                WHERE status = 'pending'
                  AND (lease_expires_at IS NULL OR lease_expires_at <= now())
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED LIMIT 1
            )
            UPDATE tool_webhook_deliveries d
            SET status = 'delivering', lease_owner = :worker_id,
                lease_expires_at = now() + make_interval(secs => :lease_seconds)
            FROM next WHERE d.id = next.id
            RETURNING d.id
            """
        ),
        {"worker_id": worker_id, "lease_seconds": _LEASE_SECONDS},
    )
    row = result.first()
    await session.commit()
    return row[0] if row is not None else None


async def reap_expired_deliveries(session: AsyncSession) -> int:
    """A worker that crashes mid-delivery leaves its row `delivering` with an expired lease;
    this reverts it to `pending` so another worker picks it up (poison-pill protection: callers
    should still cap `attempt` via `max_attempts`, enforced in `deliver_one`)."""
    result = await session.execute(
        text(
            """
            UPDATE tool_webhook_deliveries
            SET status = 'pending', lease_owner = NULL, lease_expires_at = NULL
            WHERE status = 'delivering' AND lease_expires_at <= now()
            """
        )
    )
    await session.commit()
    return int(result.rowcount)  # type: ignore[attr-defined]  # CursorResult at runtime


async def deliver_one(session: AsyncSession, secrets: SecretsStore, delivery_id: str) -> None:
    delivery = await session.get(ToolWebhookDelivery, delivery_id)
    if delivery is None:
        return
    settings = get_settings()
    secret = (await secrets.get(delivery.secret_ref)).reveal()
    body = render_payload(dict(delivery.payload), delivery.body_template_snapshot)
    delivery.attempt += 1
    result = await deliver_signed_webhook(
        delivery.url,
        secret,
        body,
        headers={"Idempotency-Key": delivery.id},
        timeout_s=settings.webhook_timeout_s,
    )
    if result.ok:
        delivery.status = "delivered"
    elif delivery.attempt >= delivery.max_attempts:
        delivery.status = "failed"
        delivery.last_error = result.detail
    else:
        # Not yet claimable by `claim_delivery` until the backoff window passes - reusing
        # `lease_expires_at` as "not retryable before" for a `pending` row costs nothing extra
        # (the claim query already checks it) and avoids a second scheduling column.
        delivery.status = "pending"
        delivery.last_error = result.detail
        delivery.lease_owner = None
        delivery.lease_expires_at = datetime.now(UTC) + timedelta(
            seconds=backoff_seconds(delivery.attempt)
        )
    await session.commit()


async def recent_deliveries(
    session: AsyncSession, *, endpoint_id: str, tool_name: str | None, limit: int = 5
) -> list[ToolWebhookDelivery]:
    target_scope: TargetScope = "endpoint" if tool_name is None else "tool"
    stmt = (
        select(ToolWebhookDelivery)
        .where(
            ToolWebhookDelivery.endpoint_id == endpoint_id,
            ToolWebhookDelivery.target_scope == target_scope,
            ToolWebhookDelivery.tool_name == tool_name,
        )
        .order_by(ToolWebhookDelivery.created_at.desc())
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars().all())


__all__ = [
    "KEYWORDS",
    "ToolWebhookIn",
    "ToolWebhookOut",
    "WebhookSecretRequired",
    "set_webhook",
    "remove_webhook",
    "webhook_out",
    "enqueue_deliveries",
    "outcome_response_payload",
    "render_payload",
    "claim_delivery",
    "reap_expired_deliveries",
    "deliver_one",
    "recent_deliveries",
]
