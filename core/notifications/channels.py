"""`notification_channels` CRUD (R6): create/list/get/update/delete, backed by the secrets store
for `password`/`secret` (never stored in the `config` JSONB itself, only a `secret://` reference).
Audit rows for every change (R6); secrets are write-only (never read back by `GET`)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Text
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.audit import record_audit
from core.common.ids import new_id
from core.common.models import Project
from core.common.secrets import SecretsStore
from core.common.settings import get_settings
from core.common.tenancy import get_tenant_id, tenant_select
from core.notifications.email import EmailChannelConfig, Security
from core.notifications.models import NotificationChannel as NotificationChannelRow
from core.notifications.webhook import WebhookChannelConfig
from core.workflows.models import Workflow

CHANNEL_TYPES = ("email", "webhook")


class ChannelNotFound(LookupError):
    pass


class ChannelInUse(RuntimeError):
    """Raised by `delete_channel` when a published workflow still references it (R6: 409)."""


class UnknownChannelType(ValueError):
    pass


class NoDefaultProject(RuntimeError):
    """Raised when the tenant has no project yet (`make bootstrap` creates the default one)."""


def _secret_ref(channel_id: str, kind: str) -> str:
    # IDs are ULIDs (Crockford base32, uppercase); secret refs only allow `[a-z0-9_-]` (R8), so
    # the id is lowercased here -- every call site goes through this one function, so writes and
    # reads always agree on the same ref.
    return f"secret://notification_channels/{channel_id.lower()}/{kind}"


async def _default_project_id(session: AsyncSession) -> str:
    """v1 has one project per tenant (R6's create body is `{type, name, config}`, no
    `project_id`); `notification_channels.project_id` is still a required FK, so channels belong
    to the tenant's one project, the same project every other v1 resource implicitly uses."""
    result = await session.execute(tenant_select(Project).order_by(Project.created_at).limit(1))
    project = result.scalars().first()
    if project is None:
        raise NoDefaultProject("no project exists for this tenant yet")
    return project.id


# ---- write-side input (plaintext secrets in; API body only) ---------------------------------


class EmailChannelWriteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    username: str | None = None
    password: str | None = None
    from_address: str = Field(min_length=3)
    security: Security = "none"
    timeout_s: float = Field(default=15, gt=0, le=120)


class WebhookChannelWriteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1)
    secret: str = Field(min_length=1)
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = Field(default_factory=lambda: get_settings().webhook_timeout_s, gt=0, le=120)


WRITE_SCHEMAS: dict[str, type[BaseModel]] = {
    "email": EmailChannelWriteConfig,
    "webhook": WebhookChannelWriteConfig,
}


def validate_write_config(channel_type: str, config: dict[str, Any]) -> BaseModel:
    try:
        schema = WRITE_SCHEMAS[channel_type]
    except KeyError as exc:
        raise UnknownChannelType(channel_type) from exc
    return schema.model_validate(config)


async def _store_config(
    secrets: SecretsStore, channel_id: str, write_config: BaseModel
) -> dict[str, Any]:
    if isinstance(write_config, EmailChannelWriteConfig):
        password_ref: str | None = None
        if write_config.password is not None:
            password_ref = _secret_ref(channel_id, "password")
            await secrets.put(password_ref, write_config.password)
        stored = EmailChannelConfig(
            host=write_config.host,
            port=write_config.port,
            username=write_config.username,
            password_ref=password_ref,
            from_address=write_config.from_address,
            security=write_config.security,
            timeout_s=write_config.timeout_s,
        )
        return stored.model_dump(mode="json")
    if isinstance(write_config, WebhookChannelWriteConfig):
        secret_ref = _secret_ref(channel_id, "secret")
        await secrets.put(secret_ref, write_config.secret)
        webhook_stored = WebhookChannelConfig(
            url=write_config.url,
            secret_ref=secret_ref,
            headers=write_config.headers,
            timeout_s=write_config.timeout_s,
        )
        return webhook_stored.model_dump(mode="json")
    raise UnknownChannelType(type(write_config).__name__)


async def _delete_secrets(secrets: SecretsStore, channel_id: str, channel_type: str) -> None:
    if channel_type == "email":
        await secrets.delete(_secret_ref(channel_id, "password"))
    elif channel_type == "webhook":
        await secrets.delete(_secret_ref(channel_id, "secret"))


async def create_channel(
    session: AsyncSession,
    secrets: SecretsStore,
    *,
    channel_type: str,
    name: str,
    config: dict[str, Any],
    actor: str,
) -> NotificationChannelRow:
    write_config = validate_write_config(channel_type, config)
    channel_id = new_id("nch")
    stored_config = await _store_config(secrets, channel_id, write_config)
    project_id = await _default_project_id(session)
    row = NotificationChannelRow(
        id=channel_id,
        tenant_id=get_tenant_id(),
        project_id=project_id,
        type=channel_type,
        name=name,
        config=stored_config,
    )
    session.add(row)
    await session.flush()
    await record_audit(
        session,
        actor=actor,
        action="notification_channel.create",
        subject_type="notification_channel",
        subject_id=channel_id,
        details={"type": channel_type, "name": name},
    )
    return row


async def list_channels(session: AsyncSession) -> list[NotificationChannelRow]:
    result = await session.execute(
        tenant_select(NotificationChannelRow).order_by(NotificationChannelRow.name)
    )
    return list(result.scalars().all())


async def get_channel(session: AsyncSession, channel_id: str) -> NotificationChannelRow:
    result = await session.execute(
        tenant_select(NotificationChannelRow).where(NotificationChannelRow.id == channel_id)
    )
    row = result.scalars().first()
    if row is None:
        raise ChannelNotFound(channel_id)
    return row


async def update_channel(
    session: AsyncSession,
    secrets: SecretsStore,
    channel_id: str,
    *,
    name: str | None,
    config: dict[str, Any] | None,
    actor: str,
) -> NotificationChannelRow:
    row = await get_channel(session, channel_id)
    if name is not None:
        row.name = name
    if config is not None:
        write_config = validate_write_config(row.type, config)
        row.config = await _store_config(secrets, channel_id, write_config)
    await record_audit(
        session,
        actor=actor,
        action="notification_channel.update",
        subject_type="notification_channel",
        subject_id=channel_id,
        details={"name": row.name},
    )
    return row


async def delete_channel(
    session: AsyncSession, secrets: SecretsStore, channel_id: str, *, actor: str
) -> None:
    row = await get_channel(session, channel_id)
    if await _channel_in_use(session, channel_id):
        raise ChannelInUse(channel_id)
    await _delete_secrets(secrets, channel_id, row.type)
    await session.delete(row)
    await record_audit(
        session,
        actor=actor,
        action="notification_channel.delete",
        subject_type="notification_channel",
        subject_id=channel_id,
        details={"name": row.name},
    )


async def _channel_in_use(session: AsyncSession, channel_id: str) -> bool:
    """R6: a published workflow's `notify` node may reference this channel by `channel_id` (the
    `webhook` variant only; see `core/blocks/notify.py`). Published workflow definitions are
    immutable JSON on `workflows.definition`; a cheap substring search over its JSONB-as-text form
    is enough to catch every reference without parsing every node config."""
    result = await session.execute(
        tenant_select(Workflow)
        .where(Workflow.status == "published")
        .where(Workflow.definition.cast(Text).contains(channel_id))
        .limit(1)
    )
    return result.scalars().first() is not None


__all__ = [
    "CHANNEL_TYPES",
    "ChannelNotFound",
    "ChannelInUse",
    "UnknownChannelType",
    "NoDefaultProject",
    "EmailChannelWriteConfig",
    "WebhookChannelWriteConfig",
    "validate_write_config",
    "create_channel",
    "list_channels",
    "get_channel",
    "update_channel",
    "delete_channel",
]
