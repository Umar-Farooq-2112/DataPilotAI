"""`runs`, `steps`, `step_queue`, `side_effects` (R3/R4)."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class Run(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "runs"
    __table_args__ = (
        Index("ix_runs_agent_id_started_at", "agent_id", desc("started_at")),
        CheckConstraint("mode IN ('practice', 'live')", name="mode_valid"),
        CheckConstraint("trigger_type IN ('schedule', 'manual')", name="trigger_type_valid"),
        CheckConstraint(
            "status IN ('queued', 'running', 'waiting_approval', 'succeeded', 'failed', "
            "'cancelled')",
            name="status_valid",
        ),
    )

    agent_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False
    )
    workflow_id: Mapped[str] = mapped_column(
        Text, ForeignKey("workflows.id", ondelete="RESTRICT"), nullable=False
    )
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    idempotency_key: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    cost_usd: Mapped[float] = mapped_column(
        Numeric(18, 8), nullable=False, server_default=text("0")
    )
    started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Step(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "steps"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "node_id",
            "item_index",
            "attempt",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_steps_run_id", "run_id"),
        CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'skipped', "
            "'waiting_approval')",
            name="status_valid",
        ),
    )

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    node_id: Mapped[str] = mapped_column(Text, nullable=False)
    node_type: Mapped[str] = mapped_column(Text, nullable=False)
    item_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    input_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    cost_usd: Mapped[float] = mapped_column(
        Numeric(18, 8), nullable=False, server_default=text("0")
    )
    started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(nullable=True)


class StepQueueEntry(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "step_queue"
    __table_args__ = (
        Index(
            "ix_step_queue_priority_ready_at",
            desc("priority"),
            "ready_at",
            postgresql_where=text("lease_owner IS NULL"),
        ),
    )

    step_id: Mapped[str] = mapped_column(
        Text, ForeignKey("steps.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    ready_at: Mapped[datetime] = mapped_column(nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(nullable=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


class SideEffect(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "side_effects"
    __table_args__ = (CheckConstraint("status IN ('started', 'done')", name="status_valid"),)

    step_id: Mapped[str] = mapped_column(
        Text, ForeignKey("steps.id", ondelete="CASCADE"), nullable=False
    )
    idem_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'started'"))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
