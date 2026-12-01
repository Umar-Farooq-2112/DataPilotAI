"""`WebhookFormatter` (R3): turns a `Notification` into the JSON body a webhook receives. Only
`generic` exists in v1; Slack, Teams and others plug in later as more formatters, selected the same
way channels are (by name), without changing `WebhookChannel`."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from core.notifications.base import Notification


class WebhookFormatter(Protocol):
    name: str

    def format(
        self,
        msg: Notification,
        *,
        event_id: str,
        created_at: datetime,
        tenant_id: str,
    ) -> dict[str, Any]: ...


class GenericFormatter:
    name = "generic"

    def format(
        self,
        msg: Notification,
        *,
        event_id: str,
        created_at: datetime,
        tenant_id: str,
    ) -> dict[str, Any]:
        return {
            "id": event_id,
            "type": "datapilot.notification",
            "created_at": created_at.isoformat(),
            "tenant_id": tenant_id,
            "agent_id": msg.agent_id,
            "run_id": msg.run_id,
            "title": msg.title,
            "message": msg.message,
            "severity": msg.severity,
            "link": msg.link,
        }


_FORMATTERS: dict[str, WebhookFormatter] = {"generic": GenericFormatter()}


def get_formatter(name: str = "generic") -> WebhookFormatter:
    return _FORMATTERS[name]


__all__ = ["WebhookFormatter", "GenericFormatter", "get_formatter"]
