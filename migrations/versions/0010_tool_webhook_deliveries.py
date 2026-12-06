"""tool_webhook_deliveries (SPEC-019 R4)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-06 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tool_webhook_deliveries",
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
        sa.Column("endpoint_id", sa.Text(), nullable=False),
        sa.Column("mcp_call_id", sa.Text(), nullable=False),
        sa.Column("target_scope", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("secret_ref", sa.Text(), nullable=False),
        sa.Column("body_template_snapshot", sa.Text(), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_tool_webhook_deliveries_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["endpoint_id"],
            ["channel_endpoints.id"],
            name=op.f("fk_tool_webhook_deliveries_endpoint_id_channel_endpoints"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["mcp_call_id"],
            ["mcp_calls.id"],
            name=op.f("fk_tool_webhook_deliveries_mcp_call_id_mcp_calls"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_webhook_deliveries")),
        sa.CheckConstraint(
            "target_scope IN ('endpoint', 'tool')",
            name=op.f("ck_tool_webhook_deliveries_target_scope_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'delivering', 'delivered', 'failed')",
            name=op.f("ck_tool_webhook_deliveries_status_valid"),
        ),
        sa.UniqueConstraint(
            "mcp_call_id",
            "target_scope",
            "tool_name",
            name=op.f("uq_tool_webhook_deliveries_target"),
        ),
    )
    op.create_index(
        "ix_tool_webhook_deliveries_status_lease",
        "tool_webhook_deliveries",
        ["status", "lease_expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_tool_webhook_deliveries_status_lease", table_name="tool_webhook_deliveries")
    op.drop_table("tool_webhook_deliveries")
