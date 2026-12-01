"""Orchestration (R5/R7/R8): resolve a channel (stored or default), send, and always record a
`notifications` row (idempotent insert by `idem_key`); `notifications` CRUD for the API; the two
system-event subscribers (R8)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy import update as sa_update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.common.db import get_session_factory
from core.common.events import Event
from core.common.ids import new_id
from core.common.secrets import SecretsStore
from core.common.settings import Settings, get_settings
from core.common.tenancy import get_tenant_id, tenant_select
from core.notifications.base import Notification, SendResult, get_channel_class
from core.notifications.channels import get_channel
from core.notifications.email import EmailChannelConfig, ResolvedEmailConfig
from core.notifications.inapp import InAppChannelConfig
from core.notifications.models import Notification as NotificationRow
from core.notifications.webhook import ResolvedWebhookConfig, WebhookChannelConfig


class NotificationNotFound(LookupError):
    pass


async def _resolve_channel(
    session: AsyncSession,
    secrets: SecretsStore,
    settings: Settings,
    *,
    channel_type: str,
    channel_id: str | None,
    to: list[str] | None,
) -> Any:
    channel_cls = get_channel_class(channel_type)
    if channel_type == "in_app":
        return channel_cls(InAppChannelConfig())

    if channel_type == "email":
        email_stored: EmailChannelConfig
        if channel_id is not None:
            row = await get_channel(session, channel_id)
            email_stored = EmailChannelConfig.model_validate(row.config)
        else:
            email_stored = EmailChannelConfig(
                host=settings.smtp_host,
                port=settings.smtp_port,
                username=None,
                password_ref=None,
                from_address=settings.smtp_from,
                security=settings.smtp_security,
                timeout_s=15,
            )
        password = (
            (await secrets.get(email_stored.password_ref)).reveal()
            if email_stored.password_ref
            else None
        )
        resolved_email = ResolvedEmailConfig(
            host=email_stored.host,
            port=email_stored.port,
            username=email_stored.username,
            password=password,
            from_address=email_stored.from_address,
            security=email_stored.security,
            timeout_s=email_stored.timeout_s,
        )
        return channel_cls(resolved_email, to=to or [])

    if channel_type == "webhook":
        assert channel_id is not None
        row = await get_channel(session, channel_id)
        webhook_stored = WebhookChannelConfig.model_validate(row.config)
        secret = (await secrets.get(webhook_stored.secret_ref)).reveal()
        resolved_headers: dict[str, str] = {}
        for key, value in webhook_stored.headers.items():
            resolved_headers[key] = (
                (await secrets.get(value)).reveal() if value.startswith("secret://") else value
            )
        resolved_webhook = ResolvedWebhookConfig(
            url=webhook_stored.url,
            secret=secret,
            headers=resolved_headers,
            timeout_s=webhook_stored.timeout_s,
        )
        return channel_cls(resolved_webhook)

    raise ValueError(f"unknown channel type: {channel_type!r}")


def _build_link(settings: Settings, *, run_id: str | None) -> str | None:
    if run_id is None:
        return None
    return f"{settings.public_base_url.rstrip('/')}/runs/{run_id}"


async def _insert_notification(
    session: AsyncSession,
    *,
    tenant_id: str,
    run_id: str | None,
    channel_type: str,
    kind: str,
    title: str,
    body: str | None,
    payload: dict[str, Any],
    status: str,
    idem_key: str,
) -> NotificationRow:
    """Idempotent insert (R4/R5): `ON CONFLICT (idem_key) DO NOTHING`, then fetch whichever row
    actually holds that key (ours, or a concurrent/earlier attempt's)."""
    notification_id = new_id("ntf")
    stmt = (
        pg_insert(NotificationRow)
        .values(
            id=notification_id,
            tenant_id=tenant_id,
            run_id=run_id,
            channel_type=channel_type,
            kind=kind,
            title=title,
            body=body,
            payload=payload,
            status=status,
            idem_key=idem_key,
        )
        .on_conflict_do_nothing(index_elements=["idem_key"])
        .returning(NotificationRow.id)
    )
    result = await session.execute(stmt)
    inserted_id = result.scalar_one_or_none()
    await session.commit()
    if inserted_id is not None:
        row = await session.get(NotificationRow, inserted_id)
        assert row is not None
        return row
    existing = (
        (await session.execute(select(NotificationRow).where(NotificationRow.idem_key == idem_key)))
        .scalars()
        .first()
    )
    assert existing is not None
    return existing


async def send_and_record(
    session_factory: Any,
    *,
    tenant_id: str,
    secrets: SecretsStore,
    settings: Settings,
    channel_type: str,
    channel_id: str | None,
    to: list[str] | None,
    title: str,
    message: str,
    run_id: str | None,
    agent_id: str | None,
    idem_key: str,
) -> dict[str, Any]:
    """The `notify` node's `fn` (R5), called from inside `ctx.side_effect`: sends over the chosen
    channel, then records a `notifications` row in its own committed transaction *before*
    returning — so a crash right after this call still leaves the row durable even though
    `ctx.side_effect`'s own bookkeeping (a separate table) has not yet been marked `done`
    (`core/engine/sideeffects.py`'s `reconcile` is what makes that safe to retry)."""
    link = _build_link(settings, run_id=run_id)
    notification = Notification(
        title=title,
        message=message,
        severity="info",
        run_id=run_id,
        agent_id=agent_id,
        link=link,
    )

    async with session_factory() as session:
        channel = await _resolve_channel(
            session, secrets, settings, channel_type=channel_type, channel_id=channel_id, to=to
        )
        send_result: SendResult = await channel.send(notification, idem_key)

    status = "unread" if channel_type == "in_app" else ("sent" if send_result.ok else "failed")
    payload = {
        "title": title,
        "message": message,
        "channel_type": channel_type,
        "channel_id": channel_id,
        "to": to,
        "delivery_detail": send_result.detail,
    }

    async with session_factory() as session:
        row = await _insert_notification(
            session,
            tenant_id=tenant_id,
            run_id=run_id,
            channel_type=channel_type,
            kind="workflow_notify",
            title=title,
            body=message,
            payload=payload,
            status=status,
            idem_key=idem_key,
        )

    delivery_status = "sent" if (channel_type == "in_app" or send_result.ok) else "failed"
    return {
        "delivery_status": delivery_status,
        "notification_id": row.id,
        "ok": channel_type == "in_app" or send_result.ok,
        "detail": send_result.detail,
    }


async def reconcile_notify(session_factory: Any, *, idem_key: str) -> dict[str, Any] | None:
    """R5's reconciler: present and `sent`/`unread` -> the recorded result (`Done`); absent ->
    `None` (`NotDone`, `fn` genuinely never ran)."""
    async with session_factory() as session:
        row = (
            (
                await session.execute(
                    select(NotificationRow).where(NotificationRow.idem_key == idem_key)
                )
            )
            .scalars()
            .first()
        )
    if row is None:
        return None
    if row.status not in ("sent", "unread"):
        return None
    return {
        "delivery_status": "sent",
        "notification_id": row.id,
        "ok": True,
        "detail": None,
    }


# ---- notifications CRUD (R7) -----------------------------------------------------------------


async def list_notifications(
    session: AsyncSession,
    *,
    status: str | None = None,
    run_id: str | None = None,
    channel_type: str | None = None,
    limit: int = 50,
    before_id: str | None = None,
) -> list[NotificationRow]:
    query = tenant_select(NotificationRow).order_by(
        NotificationRow.created_at.desc(), NotificationRow.id.desc()
    )
    if status is not None:
        query = query.where(NotificationRow.status == status)
    if run_id is not None:
        query = query.where(NotificationRow.run_id == run_id)
    if channel_type is not None:
        query = query.where(NotificationRow.channel_type == channel_type)
    if before_id is not None:
        cursor_row = await session.get(NotificationRow, before_id)
        if cursor_row is not None:
            query = query.where(NotificationRow.created_at < cursor_row.created_at)
    result = await session.execute(query.limit(limit))
    return list(result.scalars().all())


async def get_notification(session: AsyncSession, notification_id: str) -> NotificationRow:
    result = await session.execute(
        tenant_select(NotificationRow).where(NotificationRow.id == notification_id)
    )
    row = result.scalars().first()
    if row is None:
        raise NotificationNotFound(notification_id)
    return row


async def mark_read(session: AsyncSession, notification_id: str) -> NotificationRow:
    row = await get_notification(session, notification_id)
    if row.status == "unread":
        row.status = "read"
    return row


async def mark_all_read(session: AsyncSession) -> int:
    tenant_id = get_tenant_id()
    result = await session.execute(
        sa_update(NotificationRow)
        .where(NotificationRow.tenant_id == tenant_id, NotificationRow.status == "unread")
        .values(status="read")
    )
    return int(result.rowcount)  # type: ignore[attr-defined]  # CursorResult at runtime


async def unread_count(session: AsyncSession) -> int:
    result = await session.execute(
        select(func.count())
        .select_from(NotificationRow)
        .where(NotificationRow.tenant_id == get_tenant_id(), NotificationRow.status == "unread")
    )
    return int(result.scalar_one())


async def create_in_app_notification(
    session_factory: Any,
    *,
    tenant_id: str,
    run_id: str | None,
    kind: str,
    title: str,
    body: str | None,
    payload: dict[str, Any],
    idem_key: str,
) -> NotificationRow:
    """SPEC-014 R2: budgets (and any future caller outside this module) get the same idempotent
    in-app insert `handle_approval_created`/`handle_run_failed` use, without reaching into the
    module-private `_insert_notification`."""
    async with session_factory() as session:
        return await _insert_notification(
            session,
            tenant_id=tenant_id,
            run_id=run_id,
            channel_type="in_app",
            kind=kind,
            title=title,
            body=body,
            payload=payload,
            status="unread",
            idem_key=idem_key,
        )


# ---- system-event subscribers (R8) -------------------------------------------------------------


async def handle_approval_created(event: Event) -> None:
    payload = event.payload
    async with get_session_factory()() as session:
        await _insert_notification(
            session,
            tenant_id=payload["tenant_id"],
            run_id=payload["run_id"],
            channel_type="in_app",
            kind="approval_created",
            title=payload["title"],
            body=payload["message"],
            payload={"link": payload["link"]},
            status="unread",
            idem_key=f"approval.created:{payload['approval_id']}",
        )


async def handle_run_failed(event: Event) -> None:
    if not get_settings().notify_on_run_failure:
        return
    payload = event.payload
    async with get_session_factory()() as session:
        await _insert_notification(
            session,
            tenant_id=payload["tenant_id"],
            run_id=payload["run_id"],
            channel_type="in_app",
            kind="run_failed",
            title=payload["title"],
            body=payload["message"],
            payload={"link": payload["link"]},
            status="unread",
            idem_key=f"run.failed:{payload['run_id']}",
        )


__all__ = [
    "NotificationNotFound",
    "send_and_record",
    "reconcile_notify",
    "list_notifications",
    "get_notification",
    "mark_read",
    "mark_all_read",
    "unread_count",
    "handle_approval_created",
    "handle_run_failed",
    "create_in_app_notification",
]
