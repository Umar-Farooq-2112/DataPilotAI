"""`practice_reports` (R7): the practice run's report, keyed by `run_id`, surviving scratch-copy
deletion. Written once by `core/practice/hooks.py` at the end of a practice run; read by
`GET /v1/runs/{id}/practice-report`."""

from typing import Any

from sqlalchemy import ForeignKey, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin


class PracticeReport(Base, IdMixin, TenantMixin, CreatedAtMixin):
    __tablename__ = "practice_reports"
    __table_args__ = (UniqueConstraint("run_id"),)

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    report: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


__all__ = ["PracticeReport"]
