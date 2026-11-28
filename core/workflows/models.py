"""`agents` and `workflows` (R3/R4).

`agents.current_workflow_id` and `workflows.agent_id` form a cycle (an agent points at its current
workflow; a workflow belongs to an agent), so the former is a deferrable FK (R4): both rows can be
inserted in one transaction, in either order, with the check deferred to commit.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class Agent(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "agents"
    __table_args__ = (
        UniqueConstraint("project_id", "name"),
        CheckConstraint("status IN ('draft', 'practice', 'live', 'paused')", name="status_valid"),
    )

    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    connection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("connections.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"))
    current_workflow_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey("workflows.id", ondelete="SET NULL", deferrable=True, initially="DEFERRED"),
        nullable=True,
    )


class Workflow(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "workflows"
    __table_args__ = (
        UniqueConstraint("agent_id", "version"),
        CheckConstraint("version >= 1", name="version_valid"),
        CheckConstraint("schema_version >= 1", name="schema_version_valid"),
        CheckConstraint("status IN ('draft', 'published')", name="status_valid"),
        CheckConstraint(
            "status <> 'published' OR published_at IS NOT NULL", name="published_at_required"
        ),
    )

    agent_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    definition: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"))
    published_at: Mapped[datetime | None] = mapped_column(nullable=True)
