"""Notifications API (SPEC-010 R7): list (filtered, cursor), mark one or all read, unread count."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from apps.api.deps import require_admin, require_not_mcp_only_mode, tenant_db_session
from apps.api.errors import ApiError
from core.notifications import service as notifications_service
from core.notifications.models import Notification

router = APIRouter(
    tags=["notifications"],
    dependencies=[Depends(require_admin), Depends(require_not_mcp_only_mode)],
)

SessionDep = Annotated[Any, Depends(tenant_db_session)]


class NotificationOut(BaseModel):
    id: str
    run_id: str | None
    channel_type: str
    kind: str
    title: str
    body: str | None
    payload: dict[str, Any]
    status: str
    created_at: datetime

    @classmethod
    def from_model(cls, row: Notification) -> NotificationOut:
        return cls(
            id=row.id,
            run_id=row.run_id,
            channel_type=row.channel_type,
            kind=row.kind,
            title=row.title,
            body=row.body,
            payload=row.payload,
            status=row.status,
            created_at=row.created_at,
        )


class UnreadCountOut(BaseModel):
    count: int


class MarkAllReadOut(BaseModel):
    marked: int


@router.get("/v1/notifications", response_model=list[NotificationOut])
async def list_notifications_route(
    session: SessionDep,
    status: str | None = None,
    run_id: str | None = None,
    channel_type: str | None = None,
    before_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[NotificationOut]:
    rows = await notifications_service.list_notifications(
        session,
        status=status,
        run_id=run_id,
        channel_type=channel_type,
        before_id=before_id,
        limit=limit,
    )
    return [NotificationOut.from_model(row) for row in rows]


@router.get("/v1/notifications/unread-count", response_model=UnreadCountOut)
async def unread_count_route(session: SessionDep) -> UnreadCountOut:
    return UnreadCountOut(count=await notifications_service.unread_count(session))


@router.post("/v1/notifications/read-all", response_model=MarkAllReadOut)
async def mark_all_read_route(session: SessionDep) -> MarkAllReadOut:
    return MarkAllReadOut(marked=await notifications_service.mark_all_read(session))


@router.post("/v1/notifications/{notification_id}/read", response_model=NotificationOut)
async def mark_read_route(notification_id: str, session: SessionDep) -> NotificationOut:
    try:
        row = await notifications_service.mark_read(session, notification_id)
    except notifications_service.NotificationNotFound as exc:
        raise ApiError(404, "not_found", f"notification {notification_id!r} not found") from exc
    return NotificationOut.from_model(row)


__all__ = ["router"]
