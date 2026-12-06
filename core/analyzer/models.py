"""`schema_snapshots` and `knowledge_items` (R3/R4)."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class SchemaSnapshot(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "schema_snapshots"
    __table_args__ = (
        Index("ix_schema_snapshots_connection_id_taken_at", "connection_id", desc("taken_at")),
    )

    connection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("connections.id", ondelete="CASCADE"), nullable=False
    )
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    taken_at: Mapped[datetime] = mapped_column(nullable=False, server_default=text("now()"))
    # SPEC-018 R4: one human-readable summary rendered by kb_persist.
    summary_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)


class KnowledgeItem(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "knowledge_items"
    __table_args__ = (
        UniqueConstraint("connection_id", "kind", "subject", "snapshot_id"),
        Index("ix_knowledge_items_connection_id_kind_status", "connection_id", "kind", "status"),
        CheckConstraint(
            "kind IN ('table_meaning', 'column_meaning', 'relationship', 'rule', 'trend')",
            name="kind_valid",
        ),
        CheckConstraint("status IN ('suggested', 'confirmed', 'rejected')", name="status_valid"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_valid"),
    )

    connection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("connections.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("schema_snapshots.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    confidence: Mapped[float] = mapped_column(Numeric(4, 3), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'suggested'"))
    edited_by_user: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    decided_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)
