"""SPEC-019: tool-call webhook config storage, keyword body templates, and the enqueue path's
targeting logic - all pure/in-memory, no real database (mirrors `test_synthesize.py`'s pattern of
a plain unpersisted `ChannelEndpoint` plus a fake session/secrets store)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock

import pytest

from core.channels.mcp.execute import ToolCallOutcome
from core.channels.mcp.webhooks import (
    ToolWebhookIn,
    WebhookSecretRequired,
    enqueue_deliveries,
    outcome_response_payload,
    remove_webhook,
    render_payload,
    set_webhook,
    webhook_out,
)
from core.channels.models import ChannelEndpoint
from core.common.secrets import validate_ref
from core.common.tenancy import tenant_context


@pytest.fixture(autouse=True)
def _tenant() -> Iterator[None]:
    with tenant_context("ten_1"):
        yield


class FakeSecretsStore:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def put(self, ref: str, value: str) -> None:
        self.values[ref] = value

    async def get(self, ref: str) -> str:  # pragma: no cover - not exercised here
        raise NotImplementedError

    async def delete(self, ref: str) -> None:
        self.values.pop(ref, None)

    async def exists(self, ref: str) -> bool:
        return ref in self.values


class FakeSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.flush = AsyncMock()

    def add(self, obj: Any) -> None:
        self.added.append(obj)


def _endpoint(webhooks: dict[str, Any] | None = None) -> ChannelEndpoint:
    scope: dict[str, Any] = {
        "tables": ["public.orders"],
        "tools": [{"name": "get_orders"}],
    }
    if webhooks is not None:
        scope["webhooks"] = webhooks
    return ChannelEndpoint(
        id="ep_1",
        tenant_id="ten_1",
        project_id="prj_1",
        connection_id="conn_1",
        type="mcp",
        scope=scope,
        token_hash="x",
        enabled=True,
    )


# ---- render_payload (R3) -----------------------------------------------------------------------


def test_render_payload_with_no_template_sends_the_full_default_payload() -> None:
    values = {"tool_name": "get_orders", "status": "ok"}
    body = render_payload(values, None)
    assert body == b'{"tool_name":"get_orders","status":"ok"}'


def test_render_payload_substitutes_scalars_and_nests_raw_json() -> None:
    values = {"tool_name": "get_orders", "response": {"row_count": 1}}
    template = '{"tool": {{tool_name}}, "data": {{response}}}'
    body = render_payload(values, template)
    assert body == b'{"tool": "get_orders", "data": {"row_count":1}}'


def test_render_payload_ignores_unknown_placeholders() -> None:
    body = render_payload({"tool_name": "x"}, "{{not_a_keyword}}")
    assert body == b"{{not_a_keyword}}"


# ---- config storage (R1/R2) --------------------------------------------------------------------


async def test_secret_ref_is_valid_for_a_real_uppercase_ulid_endpoint_id() -> None:
    """Regression: endpoint/connection ids are uppercase Crockford-base32 ULIDs
    (`core/common/ids.py`), but `validate_ref`'s pattern is lowercase-only - a real id embedded
    verbatim in a secret ref used to raise `InvalidSecretRef` on the very first save."""
    endpoint = ChannelEndpoint(
        id="ep_01M93GFXGTEGK9SA91R4QKPJX1",
        tenant_id="ten_1",
        project_id="prj_1",
        connection_id="conn_1",
        type="mcp",
        scope={"tables": [], "tools": [{"name": "get_orders"}]},
        token_hash="x",
        enabled=True,
    )
    secrets = FakeSecretsStore()
    session = FakeSession()

    await set_webhook(
        session,  # type: ignore[arg-type]
        secrets,  # type: ignore[arg-type]
        endpoint,
        tool_name=None,
        config=ToolWebhookIn(url="https://example.com/hook", secret="s3cr3t"),
    )  # raises InvalidSecretRef before this fix

    validate_ref(endpoint.scope["webhooks"]["endpoint"]["secret_ref"])


async def test_set_webhook_stores_a_secret_reference_not_the_plaintext_secret() -> None:
    endpoint = _endpoint()
    secrets = FakeSecretsStore()
    session = FakeSession()

    await set_webhook(
        session,  # type: ignore[arg-type]
        secrets,  # type: ignore[arg-type]
        endpoint,
        tool_name=None,
        config=ToolWebhookIn(url="https://example.com/hook", secret="s3cr3t", enabled=True),
    )

    stored = endpoint.scope["webhooks"]["endpoint"]
    assert stored["url"] == "https://example.com/hook"
    assert "secret" not in stored and "s3cr3t" not in str(stored)
    assert secrets.values[stored["secret_ref"]] == "s3cr3t"

    out = webhook_out(endpoint, tool_name=None)
    assert out is not None
    assert out.has_secret is True
    assert out.url == "https://example.com/hook"


async def test_tool_level_webhook_is_independent_of_the_endpoint_level_one() -> None:
    endpoint = _endpoint()
    secrets = FakeSecretsStore()
    session = FakeSession()

    await set_webhook(
        session,  # type: ignore[arg-type]
        secrets,  # type: ignore[arg-type]
        endpoint,
        tool_name="get_orders",
        config=ToolWebhookIn(url="https://example.com/tool-hook", secret="t00l"),
    )

    assert webhook_out(endpoint, tool_name=None) is None
    tool_webhook = webhook_out(endpoint, tool_name="get_orders")
    assert tool_webhook is not None
    assert tool_webhook.url == "https://example.com/tool-hook"


async def test_set_webhook_requires_a_secret_the_first_time() -> None:
    endpoint = _endpoint()
    secrets = FakeSecretsStore()
    session = FakeSession()

    with pytest.raises(WebhookSecretRequired):
        await set_webhook(
            session,  # type: ignore[arg-type]
            secrets,  # type: ignore[arg-type]
            endpoint,
            tool_name=None,
            config=ToolWebhookIn(url="https://example.com/hook", secret=None),
        )


async def test_set_webhook_without_a_secret_keeps_the_existing_one() -> None:
    endpoint = _endpoint()
    secrets = FakeSecretsStore()
    session = FakeSession()
    await set_webhook(
        session,  # type: ignore[arg-type]
        secrets,  # type: ignore[arg-type]
        endpoint,
        tool_name=None,
        config=ToolWebhookIn(url="https://example.com/hook", secret="original"),
    )
    ref = endpoint.scope["webhooks"]["endpoint"]["secret_ref"]

    await set_webhook(
        session,  # type: ignore[arg-type]
        secrets,  # type: ignore[arg-type]
        endpoint,
        tool_name=None,
        config=ToolWebhookIn(url="https://example.com/hook-v2", secret=None),
    )

    assert endpoint.scope["webhooks"]["endpoint"]["url"] == "https://example.com/hook-v2"
    assert secrets.values[ref] == "original"


async def test_remove_webhook_deletes_the_secret_and_the_scope_entry() -> None:
    endpoint = _endpoint(
        webhooks={"endpoint": {"url": "u", "secret_ref": "secret://mcp-endpoints/ep_1/webhook"}}
    )
    secrets = FakeSecretsStore()
    secrets.values["secret://mcp-endpoints/ep_1/webhook"] = "s3cr3t"
    session = FakeSession()

    await remove_webhook(session, secrets, endpoint, tool_name=None)  # type: ignore[arg-type]

    assert webhook_out(endpoint, tool_name=None) is None
    assert "secret://mcp-endpoints/ep_1/webhook" not in secrets.values


# ---- enqueue targeting (R4) ---------------------------------------------------------------------


async def test_enqueue_does_nothing_when_no_webhook_is_configured() -> None:
    endpoint = _endpoint()
    session = FakeSession()

    await enqueue_deliveries(
        session,  # type: ignore[arg-type]
        endpoint,
        mcp_call_id="mcp_1",
        tool_name="get_orders",
        status="ok",
        duration_ms=5,
        row_count=1,
        request={},
        response={},
    )

    assert session.added == []
    session.flush.assert_not_awaited()


async def test_enqueue_creates_one_delivery_per_configured_enabled_target() -> None:
    endpoint = _endpoint(
        webhooks={
            "endpoint": {"url": "https://a", "secret_ref": "secret://a", "enabled": True},
            "tools": {
                "get_orders": {"url": "https://b", "secret_ref": "secret://b", "enabled": True}
            },
        }
    )
    session = FakeSession()

    await enqueue_deliveries(
        session,  # type: ignore[arg-type]
        endpoint,
        mcp_call_id="mcp_1",
        tool_name="get_orders",
        status="ok",
        duration_ms=5,
        row_count=1,
        request={"a": 1},
        response={"rows": []},
    )

    assert len(session.added) == 2
    scopes = {d.target_scope for d in session.added}
    assert scopes == {"endpoint", "tool"}
    for delivery in session.added:
        assert delivery.mcp_call_id == "mcp_1"
        assert delivery.payload["tool_name"] == "get_orders"
        assert delivery.payload["request"] == {"a": 1}


async def test_enqueue_skips_a_disabled_target() -> None:
    endpoint = _endpoint(
        webhooks={"endpoint": {"url": "https://a", "secret_ref": "secret://a", "enabled": False}}
    )
    session = FakeSession()

    await enqueue_deliveries(
        session,  # type: ignore[arg-type]
        endpoint,
        mcp_call_id="mcp_1",
        tool_name="get_orders",
        status="ok",
        duration_ms=5,
        row_count=1,
        request={},
        response={},
    )

    assert session.added == []


# ---- outcome_response_payload -------------------------------------------------------------------


def test_outcome_response_payload_is_json_safe_and_complete() -> None:
    outcome = ToolCallOutcome(
        status="ok",
        rows=[[1, "shipped"]],
        columns=("id", "status"),
        row_count=1,
        truncated=False,
    )
    payload = outcome_response_payload(outcome)
    assert payload["status"] == "ok"
    assert payload["columns"] == ["id", "status"]
    assert payload["rows"] == [[1, "shipped"]]
    assert payload["row_count"] == 1
