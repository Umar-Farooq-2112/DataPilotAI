"""notifications.idem_key, unique and nullable (SPEC-010 R4)

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("idem_key", sa.Text(), nullable=True))
    op.create_unique_constraint("uq_notifications_idem_key", "notifications", ["idem_key"])


def downgrade() -> None:
    op.drop_constraint("uq_notifications_idem_key", "notifications", type_="unique")
    op.drop_column("notifications", "idem_key")
