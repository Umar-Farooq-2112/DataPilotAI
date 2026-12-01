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
    op.add_column(
        "runs", sa.Column("input", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("runs", sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True))
    op.add_column("runs", sa.Column("error_code", sa.Text(), nullable=True))
    op.add_column(
        "runs",
        sa.Column(
            "cancel_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column("runs", sa.Column("subject_type", sa.Text(), nullable=True))
    op.add_column("runs", sa.Column("subject_id", sa.Text(), nullable=True))

    # `agent_id` becomes nullable: an internal run (kind != 'agent') has no agent. `workflow_id`
    # becomes nullable too (deviation from the literal R1 wording, flagged in this spec's
    # "Implemented" section): an internal run's `definition` (R2) is a copy taken at start, same
    # as an agent run's, but SPEC-008/011/013 build these from an in-memory internal workflow with
    # no `workflows` row of its own to reference (a `workflows` row always belongs to an `agents`
    # row, which a non-agent run does not have either) — keeping `workflow_id` NOT NULL would make
    # `kind != 'agent'` runs impossible to insert at all.
    op.alter_column("runs", "agent_id", existing_type=sa.Text(), nullable=True)
    op.alter_column("runs", "workflow_id", existing_type=sa.Text(), nullable=True)
    op.create_check_constraint(
        op.f("ck_runs_kind_valid"),
        "runs",
        "kind IN ('agent', 'analysis', 'build', 'suggest', 'tool')",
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
            sa.ForeignKey(
                "steps.id", ondelete="CASCADE", name=op.f("fk_steps_parent_step_id_steps")
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "steps", sa.Column("input", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column(
        "steps", sa.Column("output", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("steps", sa.Column("branch", sa.Text(), nullable=True))
    op.add_column(
        "steps",
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    # Suspension state (R9): `ctx.suspend` releases the lease and records these on the step
    # itself (no dedicated "suspensions" table — SPEC-009's `approvals` table is the
    # policy-specific case; this is the generic primitive underneath it).
    op.add_column("steps", sa.Column("suspend_kind", sa.Text(), nullable=True))
    op.add_column("steps", sa.Column("suspend_ref", sa.Text(), nullable=True))
    op.add_column(
        "steps", sa.Column("suspend_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "steps",
        sa.Column("signal_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_index("ix_steps_parent_step_id", "steps", ["parent_step_id"], unique=False)
    op.create_index(
        "ix_steps_suspend_expires_at",
        "steps",
        ["suspend_expires_at"],
        postgresql_where=sa.text("suspend_expires_at IS NOT NULL"),
    )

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
        sa.UniqueConstraint("step_id", "attempt", name=op.f("uq_step_attempts_step_id_attempt")),
    )
    op.create_index("ix_step_attempts_step_id", "step_attempts", ["step_id"], unique=False)
    op.execute(
        "CREATE TRIGGER trg_step_attempts_set_updated_at "
        "BEFORE UPDATE ON step_attempts "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at();"
    )

    # ---- test_effects (R18): what `_test_effect` writes through `ctx.side_effect`, so the chaos
    # test (R17/AC17) can assert "exactly one row per run" directly against the database, the same
    # way a real `db_write`'s exactly-once guarantee will be asserted in SPEC-009. Harmless to have
    # in every environment; only `_test_effect` (APP_ENV=test only) ever writes to it.
    op.create_table(
        "test_effects",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_test_effects_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_test_effects")),
        sa.UniqueConstraint(
            "run_id", "fingerprint", name=op.f("uq_test_effects_run_id_fingerprint")
        ),
    )
    op.execute(
        "CREATE TRIGGER trg_test_effects_set_updated_at "
        "BEFORE UPDATE ON test_effects "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at();"
    )


def downgrade() -> None:
    op.drop_table("test_effects")

    op.drop_index("ix_steps_suspend_expires_at", table_name="steps")
    op.drop_column("steps", "signal_payload")
    op.drop_column("steps", "suspend_expires_at")
    op.drop_column("steps", "suspend_ref")
    op.drop_column("steps", "suspend_kind")
    op.drop_index("ix_step_attempts_step_id", table_name="step_attempts")
    op.drop_table("step_attempts")

    op.drop_index("ix_steps_parent_step_id", table_name="steps")
    op.drop_column("steps", "max_attempts")
    op.drop_column("steps", "branch")
    op.drop_column("steps", "output")
    op.drop_column("steps", "input")
    op.drop_column("steps", "parent_step_id")

    op.drop_constraint(op.f("ck_runs_agent_id_required_for_agent_kind"), "runs", type_="check")
    op.drop_constraint(op.f("ck_runs_kind_valid"), "runs", type_="check")
    op.alter_column("runs", "workflow_id", existing_type=sa.Text(), nullable=False)
    op.alter_column("runs", "agent_id", existing_type=sa.Text(), nullable=False)
    op.drop_column("runs", "subject_id")
    op.drop_column("runs", "subject_type")
    op.drop_column("runs", "cancel_requested")
    op.drop_column("runs", "error_code")
    op.drop_column("runs", "scheduled_for")
    op.drop_column("runs", "input")
    op.drop_column("runs", "definition")
    op.drop_column("runs", "kind")
