"""`notification_channels` and `notifications` (R3/R4)."""

from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class NotificationChannel(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "notification_channels"
    __table_args__ = (
        UniqueConstraint("project_id", "name"),
        CheckConstraint("type IN ('email', 'webhook')", name="type_valid"),
    )

    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class Notification(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "notifications"
    __table_args__ = (
        Index(
            "ix_notifications_tenant_id_status_created_at",
            "tenant_id",
            "status",
            desc("created_at"),
        ),
        UniqueConstraint("idem_key", name="uq_notifications_idem_key"),
        CheckConstraint(
            "channel_type IN ('email', 'webhook', 'in_app')", name="channel_type_valid"
        ),
        CheckConstraint("status IN ('unread', 'read', 'sent', 'failed')", name="status_valid"),
    )

    run_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("runs.id", ondelete="SET NULL"), nullable=True
    )
    channel_type: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'unread'"))
    # R4/R5: the same fingerprint passed to `ctx.side_effect` (notify node) or `idem_key = event
    # type + subject id` (R8 system events); a unique, nullable index so a repeated send with the
    # same key never creates a second row.
    idem_key: Mapped[str | None] = mapped_column(Text, nullable=True)
