"""Notification channels API (SPEC-010 R6): create/list/get/update/delete, send a test message.
Secrets are write-only: `ChannelOut` never includes `config` (it would hold `*_ref` strings, not
raw secrets, but omitting it entirely is the simplest way to guarantee R6's AC7 — secrets never
appear in a response — without hand-auditing every field for every current and future channel
type)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from apps.api.deps import AuthenticatedUser, require_admin, tenant_db_session
from apps.api.errors import ApiError
from core.common.db import get_session_factory
from core.common.secrets import get_secrets_store
from core.common.settings import get_settings
from core.notifications import channels as channels_service
from core.notifications import service as notifications_service
from core.notifications.models import NotificationChannel

router = APIRouter(prefix="/v1/notification-channels", tags=["notification-channels"])

SessionDep = Annotated[Any, Depends(tenant_db_session)]
UserDep = Annotated[AuthenticatedUser, Depends(require_admin)]


class ChannelCreateRequest(BaseModel):
    type: str
    name: str
    config: dict[str, Any]


class ChannelUpdateRequest(BaseModel):
    name: str | None = None
    config: dict[str, Any] | None = None


class ChannelOut(BaseModel):
    id: str
    type: str
    name: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, row: NotificationChannel) -> ChannelOut:
        return cls(
            id=row.id,
            type=row.type,
            name=row.name,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


class TestChannelResponse(BaseModel):
    ok: bool
    detail: str | None = None


async def _get_or_404(session: Any, channel_id: str) -> NotificationChannel:
    try:
        return await channels_service.get_channel(session, channel_id)
    except channels_service.ChannelNotFound as exc:
        raise ApiError(404, "not_found", f"notification channel {channel_id!r} not found") from exc


@router.post("", response_model=ChannelOut, status_code=201, dependencies=[Depends(require_admin)])
async def create_channel_route(
    body: ChannelCreateRequest, session: SessionDep, user: UserDep
) -> ChannelOut:
    secrets = get_secrets_store()
    try:
        row = await channels_service.create_channel(
            session,
            secrets,
            channel_type=body.type,
            name=body.name,
            config=body.config,
            actor=user.id,
        )
    except channels_service.UnknownChannelType as exc:
        raise ApiError(400, "validation_failed", str(exc)) from exc
    except channels_service.NoDefaultProject as exc:
        raise ApiError(500, "internal_error", str(exc)) from exc
    return ChannelOut.from_model(row)


@router.get("", response_model=list[ChannelOut], dependencies=[Depends(require_admin)])
async def list_channels_route(session: SessionDep) -> list[ChannelOut]:
    rows = await channels_service.list_channels(session)
    return [ChannelOut.from_model(row) for row in rows]


@router.get("/{channel_id}", response_model=ChannelOut, dependencies=[Depends(require_admin)])
async def get_channel_route(channel_id: str, session: SessionDep) -> ChannelOut:
    return ChannelOut.from_model(await _get_or_404(session, channel_id))


@router.put("/{channel_id}", response_model=ChannelOut, dependencies=[Depends(require_admin)])
async def update_channel_route(
    channel_id: str, body: ChannelUpdateRequest, session: SessionDep, user: UserDep
) -> ChannelOut:
    await _get_or_404(session, channel_id)
    secrets = get_secrets_store()
    try:
        row = await channels_service.update_channel(
            session, secrets, channel_id, name=body.name, config=body.config, actor=user.id
        )
    except channels_service.UnknownChannelType as exc:
        raise ApiError(400, "validation_failed", str(exc)) from exc
    return ChannelOut.from_model(row)


@router.delete("/{channel_id}", status_code=204, dependencies=[Depends(require_admin)])
async def delete_channel_route(channel_id: str, session: SessionDep, user: UserDep) -> None:
    await _get_or_404(session, channel_id)
    secrets = get_secrets_store()
    try:
        await channels_service.delete_channel(session, secrets, channel_id, actor=user.id)
    except channels_service.ChannelInUse as exc:
        raise ApiError(
            409, "conflict", "channel is still referenced by a published workflow"
        ) from exc


@router.post(
    "/{channel_id}/test", response_model=TestChannelResponse, dependencies=[Depends(require_admin)]
)
async def test_channel_route(channel_id: str, session: SessionDep) -> TestChannelResponse:
    row = await _get_or_404(session, channel_id)
    secrets = get_secrets_store()
    settings = get_settings()
    to = ["test@datapilot.local"] if row.type == "email" else None
    result = await notifications_service.send_and_record(
        get_session_factory(),
        tenant_id=row.tenant_id,
        secrets=secrets,
        settings=settings,
        channel_type=row.type,
        channel_id=channel_id,
        to=to,
        title="Datapilot test notification",
        message="This is a test message from Datapilot AI's Settings → Notifications page.",
        run_id=None,
        agent_id=None,
        idem_key=f"channel_test:{channel_id}:{datetime.now(UTC).isoformat()}",
    )
    return TestChannelResponse(ok=bool(result["ok"]), detail=result.get("detail"))


__all__ = ["router"]
