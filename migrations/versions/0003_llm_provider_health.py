"""llm_providers health columns (SPEC-004 R7)

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("llm_providers", sa.Column("last_health_ok", sa.Boolean(), nullable=True))
    op.add_column(
        "llm_providers",
        sa.Column("last_health_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("llm_providers", sa.Column("last_health_detail", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_providers", "last_health_detail")
    op.drop_column("llm_providers", "last_health_checked_at")
    op.drop_column("llm_providers", "last_health_ok")
