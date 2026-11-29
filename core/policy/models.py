"""`approvals` (R3/R4) and the policy decision types (SPEC-009 R2)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict
from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.common.models import Base, CreatedAtMixin, IdMixin, TenantMixin, UpdatedAtMixin


class Approval(Base, IdMixin, TenantMixin, CreatedAtMixin, UpdatedAtMixin):
    __tablename__ = "approvals"
    __table_args__ = (
        Index(
            "ix_approvals_pending",
            "status",
            postgresql_where=text("status = 'pending'"),
        ),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired')", name="status_valid"
        ),
    )

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    step_id: Mapped[str] = mapped_column(
        Text, ForeignKey("steps.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    preview: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    decided_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(nullable=False)


# ---- Policy engine (R2) --------------------------------------------------------------------

DecisionResult = Literal["allow", "approve", "block"]
_STRICTNESS: dict[DecisionResult, int] = {"allow": 0, "approve": 1, "block": 2}


def stricter(a: DecisionResult, b: DecisionResult) -> DecisionResult:
    """`allow < approve < block` (R2): the strictest of two results wins."""
    return a if _STRICTNESS[a] >= _STRICTNESS[b] else b


class ActionKind(str):
    """`ProposedAction.kind` values (R2); kept as a plain str subtype (not an enum) so a future
    kind needs no code change to the type, only a new rule that recognizes it."""


class Reason(BaseModel):
    """One rule's explanation for its result (R2): human-readable (`message`) and
    machine-readable (`rule`, `code`, `details`)."""

    model_config = ConfigDict(frozen=True)

    rule: str
    code: str
    message: str
    details: dict[str, Any] = {}


class Decision(BaseModel):
    """A `PolicyRule.evaluate` or `evaluate_all` result (R2)."""

    model_config = ConfigDict(frozen=True)

    result: DecisionResult
    reasons: tuple[Reason, ...] = ()


class ProposedAction(BaseModel):
    """What is being evaluated (R2): `kind` is `db_write`, `mcp_write` or `manual_approval`;
    `details` carries whatever that kind's rules need (e.g. a `db_write`'s SQL and preview)."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    kind: Literal["db_write", "mcp_write", "manual_approval"]
    details: dict[str, Any] = {}


class PolicyContext(BaseModel):
    """Everything a `PolicyRule` may need (R2): the connection, the agent/workflow, settings and
    confirmed knowledge items are all passed as plain data so rules stay pure and fail-closed
    testable without a database."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    connection_id: str | None = None
    has_write_login: bool = False
    workflow_has_db_write: bool = False
    node_approval_mode: str = "always"
    run_mode: str = "live"
    confirmed_rules: tuple[dict[str, Any], ...] = ()
    settings: dict[str, Any] = {}


@runtime_checkable
class PolicyRule(Protocol):
    """Exactly `docs/architecture/overview.md`'s interface (R2). `evaluate` must not raise for a
    well-formed `action`/`ctx`; `evaluate_all` treats any exception as `block` (fail closed)."""

    name: str

    async def evaluate(self, action: ProposedAction, ctx: PolicyContext) -> Decision: ...


__all__ = [
    "Approval",
    "ActionKind",
    "Decision",
    "DecisionResult",
    "PolicyContext",
    "PolicyRule",
    "ProposedAction",
    "Reason",
    "stricter",
]
