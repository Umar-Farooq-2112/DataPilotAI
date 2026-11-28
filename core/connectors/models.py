"""The `connections` table (R3/R4): one row per customer-database connection."""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class Connection(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "connections"
    __table_args__ = (
        UniqueConstraint("project_id", "name"),
        CheckConstraint("engine IN ('postgres')", name="engine_valid"),
        CheckConstraint("port BETWEEN 1 AND 65535", name="port_valid"),
        CheckConstraint("status IN ('untested', 'ready', 'failed')", name="status_valid"),
    )

    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    engine: Mapped[str] = mapped_column(Text, nullable=False)
    host: Mapped[str] = mapped_column(Text, nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    database: Mapped[str] = mapped_column(Text, nullable=False)
    ssl_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'prefer'"))
    read_secret_ref: Mapped[str] = mapped_column(Text, nullable=False)
    write_secret_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'untested'"))
    last_tested_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
