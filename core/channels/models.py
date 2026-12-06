"""`channel_endpoints` (R3/R4), `mcp_calls` (SPEC-013 R1, R9) and `tool_webhook_deliveries`
(SPEC-019 R4)."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class ChannelEndpoint(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "channel_endpoints"
    __table_args__ = (CheckConstraint("type IN ('mcp')", name="type_valid"),)

    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    connection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("connections.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


class McpCall(Base, IdMixin, TenantMixin, CreatedAtMixin):
    """One MCP tool call, read or write, from an MCP client or the admin UI's "Try it" panel
    (SPEC-013 R1/R9). Append-only (no `UpdatedAtMixin`), 30-day retention via a scheduler cleanup
    job (`core/channels/mcp/cleanup.py`). Arguments are never stored, only `args_hash`."""

    __tablename__ = "mcp_calls"
    __table_args__ = (
        CheckConstraint("source IN ('mcp', 'ui')", name="source_valid"),
        CheckConstraint(
            "status IN ('ok', 'error', 'blocked', 'rate_limited', 'pending_approval')",
            name="status_valid",
        ),
        Index("ix_mcp_calls_endpoint_id_created_at", "endpoint_id", text("created_at DESC")),
    )

    endpoint_id: Mapped[str] = mapped_column(
        Text, ForeignKey("channel_endpoints.id", ondelete="CASCADE"), nullable=False
    )
    tool: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    args_hash: Mapped[str] = mapped_column(Text, nullable=False)


class ToolWebhookDelivery(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    """One queued/attempted webhook delivery for a tool call (SPEC-019 R4). Durable: the worker
    claims a row with a lease (`lease_owner`/`lease_expires_at`, mirroring `core/engine/runner.py`'s
    `claim_step`), so a crash mid-delivery does not strand it forever. `payload`/
    `body_template_snapshot` are captured at enqueue time, not read live from the endpoint's current
    webhook config, so a later config edit never changes what an already-queued delivery sends."""

    __tablename__ = "tool_webhook_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "mcp_call_id", "target_scope", "tool_name", name="uq_tool_webhook_deliveries_target"
        ),
        CheckConstraint("target_scope IN ('endpoint', 'tool')", name="target_scope_valid"),
        CheckConstraint(
            "status IN ('pending', 'delivering', 'delivered', 'failed')", name="status_valid"
        ),
        Index(
            "ix_tool_webhook_deliveries_status_lease",
            "status",
            "lease_expires_at",
        ),
    )

    endpoint_id: Mapped[str] = mapped_column(
        Text, ForeignKey("channel_endpoints.id", ondelete="CASCADE"), nullable=False
    )
    mcp_call_id: Mapped[str] = mapped_column(
        Text, ForeignKey("mcp_calls.id", ondelete="CASCADE"), nullable=False
    )
    target_scope: Mapped[str] = mapped_column(Text, nullable=False)
    tool_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    secret_ref: Mapped[str] = mapped_column(Text, nullable=False)
    body_template_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    lease_owner: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(nullable=True)
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
