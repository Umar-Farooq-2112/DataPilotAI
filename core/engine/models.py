"""`runs`, `steps`, `step_queue`, `side_effects`, `step_attempts` (R3/R4, SPEC-007 R1)."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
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
        CheckConstraint(
            "kind IN ('agent', 'analysis', 'build', 'suggest', 'tool')", name="kind_valid"
        ),
        CheckConstraint(
            "kind <> 'agent' OR agent_id IS NOT NULL", name="agent_id_required_for_agent_kind"
        ),
    )

    agent_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("agents.id", ondelete="RESTRICT"), nullable=True
    )
    # Nullable (deviation from the literal R1 wording; see migration 0004's comment and this
    # spec's "Implemented" section): an internal run (kind != 'agent') has no `workflows` row.
    workflow_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("workflows.id", ondelete="RESTRICT"), nullable=True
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

    # SPEC-007 R1
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'agent'"))
    definition: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    input: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    scheduled_for: Mapped[datetime | None] = mapped_column(nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    subject_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    subject_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    # SPEC-014 R3: the W3C `traceparent` carrier of the request (or scheduler tick) that created
    # this run; every step attempt's span re-extracts this same carrier as its parent, so a worker
    # restart mid-run still continues one trace (R3/AC8).
    trace_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # SPEC-014 R2: set once `budget.max_usd_per_run` is exceeded; advisory only, never blocks.
    over_budget: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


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
        Index("ix_steps_parent_step_id", "parent_step_id"),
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

    # SPEC-007 R1
    parent_step_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("steps.id", ondelete="CASCADE"), nullable=True
    )
    input: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    branch: Mapped[str | None] = mapped_column(Text, nullable=True)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    suspend_kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    suspend_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    suspend_expires_at: Mapped[datetime | None] = mapped_column(nullable=True)
    signal_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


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


class StepAttempt(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    """One worker's attempt at one step (SPEC-007 R1/R5): the lease/retry/reaper audit trail."""

    __tablename__ = "step_attempts"
    __table_args__ = (
        UniqueConstraint("step_id", "attempt"),
        Index("ix_step_attempts_step_id", "step_id"),
        CheckConstraint(
            "outcome IS NULL OR outcome IN "
            "('succeeded', 'failed', 'retry', 'lease_expired', 'suspended', 'cancelled')",
            name="outcome_valid",
        ),
    )

    step_id: Mapped[str] = mapped_column(
        Text, ForeignKey("steps.id", ondelete="CASCADE"), nullable=False
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(nullable=True)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
