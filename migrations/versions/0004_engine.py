"""Durable engine columns and step_attempts (SPEC-007 R1)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # ---- runs ---------------------------------------------------------------------------
    op.add_column(
        "runs", sa.Column("kind", sa.Text(), server_default=sa.text("'agent'"), nullable=False)
    )
    op.add_column(
        "runs",
        sa.Column(
            "definition",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("runs", sa.Column("input", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column(
        "runs", sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("runs", sa.Column("error_code", sa.Text(), nullable=True))
    op.add_column(
        "runs",
        sa.Column(
            "cancel_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column("runs", sa.Column("subject_type", sa.Text(), nullable=True))
    op.add_column("runs", sa.Column("subject_id", sa.Text(), nullable=True))

    # `agent_id` becomes nullable: an internal run (kind != 'agent') has no agent.
    op.alter_column("runs", "agent_id", existing_type=sa.Text(), nullable=True)
    op.create_check_constraint(
        op.f("ck_runs_kind_valid"), "runs", "kind IN ('agent', 'analysis', 'build', 'suggest', 'tool')"
    )
    op.create_check_constraint(
        op.f("ck_runs_agent_id_required_for_agent_kind"),
        "runs",
        "kind <> 'agent' OR agent_id IS NOT NULL",
    )

    # ---- steps ----------------------------------------------------------------------------
    op.add_column(
        "steps",
        sa.Column(
            "parent_step_id",
            sa.Text(),
            sa.ForeignKey("steps.id", ondelete="CASCADE", name=op.f("fk_steps_parent_step_id_steps")),
            nullable=True,
        ),
    )
    op.add_column("steps", sa.Column("input", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("steps", sa.Column("output", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("steps", sa.Column("branch", sa.Text(), nullable=True))
    op.add_column(
        "steps",
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    op.create_index("ix_steps_parent_step_id", "steps", ["parent_step_id"], unique=False)

    # ---- step_attempts (new) ---------------------------------------------------------------
    op.create_table(
        "step_attempts",
        sa.Column("step_id", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("worker_id", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("error", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN "
            "('succeeded', 'failed', 'retry', 'lease_expired', 'suspended', 'cancelled')",
            name=op.f("ck_step_attempts_outcome_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["step_id"],
            ["steps.id"],
            name=op.f("fk_step_attempts_step_id_steps"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_step_attempts_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_step_attempts")),
        sa.UniqueConstraint(
            "step_id", "attempt", name=op.f("uq_step_attempts_step_id_attempt")
        ),
    )
    op.create_index("ix_step_attempts_step_id", "step_attempts", ["step_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_step_attempts_step_id", table_name="step_attempts")
    op.drop_table("step_attempts")

    op.drop_index("ix_steps_parent_step_id", table_name="steps")
    op.drop_column("steps", "max_attempts")
    op.drop_column("steps", "branch")
    op.drop_column("steps", "output")
    op.drop_column("steps", "input")
    op.drop_column("steps", "parent_step_id")

    op.drop_constraint("ck_runs_agent_id_required_for_agent_kind", "runs", type_="check")
    op.drop_constraint("ck_runs_kind_valid", "runs", type_="check")
    op.alter_column("runs", "agent_id", existing_type=sa.Text(), nullable=False)
    op.drop_column("runs", "subject_id")
    op.drop_column("runs", "subject_type")
    op.drop_column("runs", "cancel_requested")
    op.drop_column("runs", "error_code")
    op.drop_column("runs", "scheduled_for")
    op.drop_column("runs", "input")
    op.drop_column("runs", "definition")
    op.drop_column("runs", "kind")
