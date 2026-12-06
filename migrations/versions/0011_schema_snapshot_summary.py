"""schema_snapshots.summary_markdown (SPEC-018 R4)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-06 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("schema_snapshots", sa.Column("summary_markdown", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("schema_snapshots", "summary_markdown")
