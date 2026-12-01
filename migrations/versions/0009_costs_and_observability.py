"""budgets, runs.trace_context (SPEC-014 R2/R3)

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-01 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "budgets",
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
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("agent_id", sa.Text(), nullable=True),
        sa.Column("period", sa.Text(), nullable=False),
        sa.Column("limit_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("warn_pct", sa.Integer(), nullable=False, server_default=sa.text("80")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.CheckConstraint("scope IN ('tenant', 'agent')", name=op.f("ck_budgets_scope_valid")),
        sa.CheckConstraint("period IN ('day', 'month')", name=op.f("ck_budgets_period_valid")),
        sa.CheckConstraint(
            "scope = 'tenant' OR agent_id IS NOT NULL", name=op.f("ck_budgets_agent_id_required")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_budgets_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("fk_budgets_agent_id_agents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_budgets")),
    )
    # NULLS NOT DISTINCT so a tenant-scope row (agent_id NULL) is still unique per period.
    op.execute(
        "CREATE UNIQUE INDEX uq_budgets_scope_agent_period ON budgets "
        "(tenant_id, scope, agent_id, period) NULLS NOT DISTINCT"
    )
    op.execute(
        "CREATE TRIGGER trg_budgets_set_updated_at "
        "BEFORE UPDATE ON budgets "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at();"
    )

    op.add_column(
        "runs",
        sa.Column("trace_context", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column("over_budget", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index(
        "ix_cost_entries_tenant_id_provider_model_created_at",
        "cost_entries",
        ["tenant_id", "provider", "model", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_cost_entries_tenant_id_provider_model_created_at", table_name="cost_entries")
    op.drop_column("runs", "over_budget")
    op.drop_column("runs", "trace_context")
    op.drop_index("uq_budgets_scope_agent_period", table_name="budgets")
    op.drop_table("budgets")
