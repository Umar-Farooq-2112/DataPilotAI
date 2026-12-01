"""Notification channel config validation and secret storage (SPEC-010 R6/AC7): a plaintext
secret from the API body never ends up in the stored `config` — only a `secret://` reference
does."""

from __future__ import annotations

import pytest

from core.common.ids import new_id
from core.common.secrets import validate_ref
from core.notifications.channels import (
    EmailChannelWriteConfig,
    UnknownChannelType,
    WebhookChannelWriteConfig,
    _secret_ref,
    _store_config,
    validate_write_config,
)
from core.notifications.email import EmailChannelConfig
from core.notifications.webhook import WebhookChannelConfig


@pytest.fixture(autouse=True)
def _env(base_env: None) -> None:
    return None


class FakeSecretsStore:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def put(self, ref: str, value: str) -> None:
        self.values[ref] = value

    async def get(self, ref: str) -> str:  # pragma: no cover - not used by these tests
        raise NotImplementedError

    async def delete(self, ref: str) -> None:
        self.values.pop(ref, None)

    async def exists(self, ref: str) -> bool:
        return ref in self.values


def test_validate_write_config_rejects_unknown_type() -> None:
    try:
        validate_write_config("sms", {})
        raise AssertionError("expected UnknownChannelType")
    except UnknownChannelType:
        pass


async def test_email_write_config_stores_a_secret_reference_not_the_password() -> None:
    secrets = FakeSecretsStore()
    write_config = EmailChannelWriteConfig(
        host="smtp.example.com",
        port=587,
        username="bot",
        password="hunter2",
        from_address="noreply@example.com",
        security="starttls",
    )
    stored = await _store_config(secrets, "nch_test1", write_config)
    parsed = EmailChannelConfig.model_validate(stored)

    assert "hunter2" not in stored.values()
    assert parsed.password_ref is not None
    assert parsed.password_ref.startswith("secret://notification_channels/nch_test1/")
    assert secrets.values[parsed.password_ref] == "hunter2"
    assert "password" not in stored


async def test_webhook_write_config_stores_a_secret_reference_not_the_secret() -> None:
    secrets = FakeSecretsStore()
    write_config = WebhookChannelWriteConfig(url="https://example.com/hook", secret="supersecret")
    stored = await _store_config(secrets, "nch_test2", write_config)
    parsed = WebhookChannelConfig.model_validate(stored)

    assert parsed.secret_ref.startswith("secret://notification_channels/nch_test2/")
    assert secrets.values[parsed.secret_ref] == "supersecret"
    assert "secret" not in stored


def test_secret_ref_is_valid_for_a_real_ulid_channel_id() -> None:
    """A real channel id is a ULID (Crockford base32, uppercase) -- `validate_ref` only allows
    lowercase, so without lowercasing, every real channel's secret ref would be rejected
    (caught by actually running the stack, not by the fakes above's hand-picked all-lowercase
    test ids like "nch_test1")."""
    channel_id = new_id("nch")
    ref = _secret_ref(channel_id, "password")
    assert validate_ref(ref) == ref


async def test_email_without_password_leaves_password_ref_none() -> None:
    secrets = FakeSecretsStore()
    write_config = EmailChannelWriteConfig(
        host="h", port=25, from_address="a@b.com", security="none"
    )
    stored = await _store_config(secrets, "nch_test3", write_config)
    assert stored["password_ref"] is None
    assert secrets.values == {}
