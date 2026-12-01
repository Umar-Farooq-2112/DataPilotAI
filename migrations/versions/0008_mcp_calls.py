"""mcp_calls (SPEC-013 R1)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-01 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mcp_calls",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("endpoint_id", sa.Text(), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("args_hash", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_mcp_calls_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id"], ["channel_endpoints.id"],
            name=op.f("fk_mcp_calls_endpoint_id_channel_endpoints"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_calls")),
        sa.CheckConstraint("source IN ('mcp', 'ui')", name=op.f("ck_mcp_calls_source_valid")),
        sa.CheckConstraint(
            "status IN ('ok', 'error', 'blocked', 'rate_limited', 'pending_approval')",
            name=op.f("ck_mcp_calls_status_valid"),
        ),
    )
    op.create_index(
        "ix_mcp_calls_endpoint_id_created_at",
        "mcp_calls",
        ["endpoint_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_mcp_calls_endpoint_id_created_at", table_name="mcp_calls")
    op.drop_table("mcp_calls")
