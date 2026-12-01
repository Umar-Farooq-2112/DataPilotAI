"""`NotificationChannel` (R1): `docs/architecture/overview.md`'s interface, plus the registry by
`type`. `email`, `webhook` and `in_app` register themselves at import time (`core/notifications/
email.py`, `webhook.py`, `inapp.py`)."""

from __future__ import annotations

import builtins
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

Severity = Literal["info", "warning", "error"]


class Notification(BaseModel):
    model_config = ConfigDict(frozen=True)

    title: str
    message: str
    severity: Severity = "info"
    run_id: str | None = None
    agent_id: str | None = None
    link: str | None = None


class SendResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    detail: str | None = None
    provider_message_id: str | None = None


@runtime_checkable
class NotificationChannel(Protocol):
    """Matches `docs/architecture/overview.md` exactly: `type`/`config_schema` are class-level,
    `send` takes only the message and the idempotency key. An implementation's `__init__` takes
    its already-resolved config (secret references already decrypted to plain values by the
    caller, `core/notifications/service.py`) so `send` itself never touches the secrets store."""

    type: str
    config_schema: builtins.type[BaseModel]

    async def send(self, msg: Notification, idem_key: str) -> SendResult: ...


_REGISTRY: dict[str, builtins.type[Any]] = {}


def register_channel(channel_type: str, channel_cls: builtins.type[Any]) -> builtins.type[Any]:
    _REGISTRY[channel_type] = channel_cls
    return channel_cls


def get_channel_class(channel_type: str) -> builtins.type[Any]:
    try:
        return _REGISTRY[channel_type]
    except KeyError as exc:
        raise UnknownChannelType(channel_type) from exc


class UnknownChannelType(LookupError):
    pass


__all__ = [
    "Severity",
    "Notification",
    "SendResult",
    "NotificationChannel",
    "register_channel",
    "get_channel_class",
    "UnknownChannelType",
]
