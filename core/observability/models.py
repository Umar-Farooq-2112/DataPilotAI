"""`budgets` (SPEC-014 R2): advisory spend limits, evaluated by the scheduler leader every 5
minutes. Uniqueness is per `(tenant_id, scope, agent_id, period)` with `NULLS NOT DISTINCT` (the
migration creates that index directly; SQLAlchemy's `UniqueConstraint` can't express "nulls not
distinct" portably), so a tenant-scope row (`agent_id IS NULL`) is still unique per period.
"""

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, Numeric, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class Budget(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "budgets"
    __table_args__ = (
        CheckConstraint("scope IN ('tenant', 'agent')", name="scope_valid"),
        CheckConstraint("period IN ('day', 'month')", name="period_valid"),
        CheckConstraint("scope = 'tenant' OR agent_id IS NOT NULL", name="agent_id_required"),
    )

    scope: Mapped[str] = mapped_column(Text, nullable=False)
    agent_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("agents.id", ondelete="CASCADE"), nullable=True
    )
    period: Mapped[str] = mapped_column(Text, nullable=False)
    limit_usd: Mapped[float] = mapped_column(Numeric(18, 8), nullable=False)
    warn_pct: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("80"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


__all__ = ["Budget"]
