"""The `email` channel (R2): SMTP via `aiosmtplib`. `Message-ID` is deterministic
(`<{idem_key}@datapilot.local>`) so a retried send reuses the same `Message-ID` rather than
creating a distinct message in the receiving mailbox."""

from __future__ import annotations

from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Literal

import aiosmtplib
from pydantic import BaseModel, ConfigDict, Field

from core.notifications.base import Notification, SendResult, register_channel

Security = Literal["none", "starttls", "tls"]


class EmailChannelConfig(BaseModel):
    """The *stored* shape (`notification_channels.config` for `type='email'`, and the default
    SMTP settings when a node uses `channel: email` with no stored channel): `password_ref` is a
    secret reference, resolved to a plain value only at send time (`core/notifications/
    service.py`)."""

    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    username: str | None = None
    password_ref: str | None = None
    from_address: str = Field(min_length=3)
    security: Security = "none"
    timeout_s: float = Field(default=15, gt=0, le=120)


class ResolvedEmailConfig(BaseModel):
    """What `EmailChannel` actually sends with: `password_ref` replaced by the decrypted value."""

    model_config = ConfigDict(extra="forbid")

    host: str
    port: int
    username: str | None = None
    password: str | None = None
    from_address: str
    security: Security = "none"
    timeout_s: float = 15


def _build_message(
    msg: Notification, *, from_address: str, to: list[str], idem_key: str, run_link: str | None
) -> MIMEMultipart:
    message = MIMEMultipart("alternative")
    message["Subject"] = msg.title
    message["From"] = from_address
    message["To"] = ", ".join(to)
    message["Message-ID"] = f"<{idem_key}@datapilot.local>"
    if msg.run_id is not None:
        message["X-Datapilot-Run"] = msg.run_id

    link = run_link or msg.link
    text_body = msg.message if link is None else f"{msg.message}\n\n{link}"
    html_link = f'<p><a href="{link}">{link}</a></p>' if link else ""
    html_body = f"<p>{msg.message}</p>{html_link}"

    message.attach(MIMEText(text_body, "plain"))
    message.attach(MIMEText(html_body, "html"))
    return message


class EmailChannel:
    type = "email"
    config_schema = EmailChannelConfig

    def __init__(self, config: ResolvedEmailConfig, *, to: list[str]) -> None:
        self._config = config
        self._to = to

    async def send(self, msg: Notification, idem_key: str) -> SendResult:
        config = self._config
        message = _build_message(
            msg,
            from_address=config.from_address,
            to=self._to,
            idem_key=idem_key,
            run_link=msg.link,
        )
        try:
            await aiosmtplib.send(
                message,
                hostname=config.host,
                port=config.port,
                username=config.username,
                password=config.password,
                use_tls=config.security == "tls",
                start_tls=config.security == "starttls",
                timeout=config.timeout_s,
            )
        except aiosmtplib.errors.SMTPException as exc:
            return SendResult(ok=False, detail=str(exc))
        except OSError as exc:
            return SendResult(ok=False, detail=str(exc))
        return SendResult(ok=True, provider_message_id=message["Message-ID"])


register_channel("email", EmailChannel)

__all__ = ["EmailChannelConfig", "ResolvedEmailConfig", "EmailChannel"]
