"""The `in_app` channel (R4): delivery *is* inserting the `notifications` row, which
`core/notifications/service.py` does unconditionally for every channel (R5's "always writes a
notifications row for history"). `send` itself is a no-op that always succeeds."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from core.notifications.base import Notification, SendResult, register_channel


class InAppChannelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InAppChannel:
    type = "in_app"
    config_schema = InAppChannelConfig

    def __init__(self, config: InAppChannelConfig | None = None) -> None:
        self._config = config or InAppChannelConfig()

    async def send(self, msg: Notification, idem_key: str) -> SendResult:
        return SendResult(ok=True)


register_channel("in_app", InAppChannel)

__all__ = ["InAppChannelConfig", "InAppChannel"]
