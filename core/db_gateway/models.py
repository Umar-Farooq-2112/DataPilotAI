"""`undo_log` (R3/R4): owned by db_gateway, written in the same transaction as a write."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class UndoLogEntry(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "undo_log"
    __table_args__ = (
        Index("ix_undo_log_step_id", "step_id"),
        Index("ix_undo_log_connection_id_table_name", "connection_id", "table_name"),
        CheckConstraint("undo_status IN ('none', 'undone', 'conflict')", name="undo_status_valid"),
    )

    step_id: Mapped[str] = mapped_column(
        Text, ForeignKey("steps.id", ondelete="RESTRICT"), nullable=False
    )
    connection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("connections.id", ondelete="RESTRICT"), nullable=False
    )
    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    primary_key: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    applied_at: Mapped[datetime] = mapped_column(nullable=False)
    undo_status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"))
    undone_at: Mapped[datetime | None] = mapped_column(nullable=True)
