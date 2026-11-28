"""`channel_endpoints` (R3/R4)."""

from typing import Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class ChannelEndpoint(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "channel_endpoints"
    __table_args__ = (CheckConstraint("type IN ('mcp')", name="type_valid"),)

    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    connection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("connections.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
