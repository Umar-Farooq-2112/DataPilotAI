"""Suggestions builder columns (SPEC-011 R1)

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-30 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("suggestions", sa.Column("template_id", sa.Text(), nullable=True))
    op.add_column("suggestions", sa.Column("score", sa.Numeric(6, 3), nullable=True))
    op.add_column(
        "suggestions",
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "suggestions", sa.Column("spec", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("suggestions", sa.Column("generated_by", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_suggestions_generated_by_valid"),
        "suggestions",
        "generated_by IS NULL OR generated_by IN ('template', 'llm')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_suggestions_generated_by_valid"), "suggestions", type_="check")
    op.drop_column("suggestions", "generated_by")
    op.drop_column("suggestions", "spec")
    op.drop_column("suggestions", "evidence")
    op.drop_column("suggestions", "score")
    op.drop_column("suggestions", "template_id")
