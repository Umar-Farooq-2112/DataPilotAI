"""`llm_providers`, `model_routes`, `model_prices`, `cost_entries` (R3/R4).

`model_routes.provider_name` references `llm_providers.name` by value, not by foreign key: routes
are tenant-scoped configuration edited independently of provider rows, and the gateway (SPEC-004)
resolves the name at call time.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class LlmProvider(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "llm_providers"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)

    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    api_key_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    # SPEC-004 R7: POST /v1/llm/providers/{name}/health stores its result here.
    last_health_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_health_checked_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_health_detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class ModelRoute(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "model_routes"
    __table_args__ = (
        UniqueConstraint("tenant_id", "tier", "position"),
        CheckConstraint("tier IN ('small', 'mid', 'top', 'decide')", name="tier_valid"),
        CheckConstraint("position >= 0", name="position_valid"),
        CheckConstraint("mode IN ('generate', 'structured_generate', 'decide')", name="mode_valid"),
    )

    tier: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_name: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'generate'"))
    capabilities_override: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class ModelPrice(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "model_prices"
    __table_args__ = (UniqueConstraint("provider_kind", "model", "effective_from"),)

    provider_kind: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    input_per_mtok: Mapped[float] = mapped_column(Numeric(18, 8), nullable=False)
    output_per_mtok: Mapped[float] = mapped_column(Numeric(18, 8), nullable=False)
    cached_input_per_mtok: Mapped[float] = mapped_column(Numeric(18, 8), nullable=False)
    effective_from: Mapped[datetime] = mapped_column(nullable=False)


class CostEntry(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "cost_entries"
    __table_args__ = (
        Index("ix_cost_entries_run_id", "run_id"),
        Index("ix_cost_entries_tenant_id_created_at", "tenant_id", "created_at"),
        CheckConstraint("status IN ('ok', 'error')", name="status_valid"),
    )

    run_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("runs.id", ondelete="SET NULL"), nullable=True
    )
    step_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("steps.id", ondelete="SET NULL"), nullable=True
    )
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    tokens_in: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    tokens_out: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cached_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    usd: Mapped[float] = mapped_column(Numeric(18, 8), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ok'"))
    error_class: Mapped[str | None] = mapped_column(Text, nullable=True)
