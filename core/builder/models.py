"""`suggestions` (R3/R4, SPEC-011 R1)."""

from typing import Any

from sqlalchemy import ARRAY, CheckConstraint, ForeignKey, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class Suggestion(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "suggestions"
    __table_args__ = (
        CheckConstraint("kind IN ('agent', 'mcp_tool', 'workflow')", name="kind_valid"),
        CheckConstraint("status IN ('new', 'built', 'dismissed')", name="status_valid"),
        CheckConstraint(
            "generated_by IS NULL OR generated_by IN ('template', 'llm')",
            name="generated_by_valid",
        ),
    )

    connection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("connections.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    knowledge_item_ids: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'new'"))
    built_agent_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("agents.id", ondelete="SET NULL"), nullable=True
    )

    # SPEC-011 R1
    template_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    score: Mapped[float | None] = mapped_column(Numeric(6, 3), nullable=True)
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    spec: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    generated_by: Mapped[str | None] = mapped_column(Text, nullable=True)
