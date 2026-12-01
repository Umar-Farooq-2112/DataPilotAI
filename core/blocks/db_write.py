"""The `db_write` node (R4/R9): runs a single `UPDATE` or `INSERT` (never `DELETE` or DDL),
validated, previewed and policy-checked by `ctx.db.propose_write` (SPEC-009 R1-R4), approved by a
human when required (R5), applied exactly once via `ctx.side_effect` (R6/R7)."""

from __future__ import annotations

import builtins
import hashlib
import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.blocks.types import is_path_ref
from core.common.settings import get_settings
from core.connectors.base import ValidatedWriteSQL, WritePreview
from core.engine.errors import PolicyBlocked
from core.workflows import expressions

APPROVAL_PATTERN = r"^(auto|always|auto_if_rows_under:\d+)$"
MAX_CONFLICT_RETRIES = 3


class DbWriteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    expected_max_rows: int | None = Field(default=None, ge=1, le=10_000)
    approval: str = Field(default="always", pattern=APPROVAL_PATTERN)

    @field_validator("approval")
    @classmethod
    def _check_rows_under_range(cls, value: str) -> str:
        if value.startswith("auto_if_rows_under:"):
            n = int(value.split(":", 1)[1])
            if not (1 <= n <= 10_000):
                raise ValueError("auto_if_rows_under:N requires N between 1 and 10,000")
        return value


class DbWriteOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    affected_rows: int
    undo_ref: str | None = None


DB_WRITE_EXAMPLE: dict[str, Any] = {
    "sql": "UPDATE orders SET status = 'followed_up' WHERE order_id = :order_id",
    "params": {"order_id": {"path": "each.item.order_id"}},
    "approval": "auto_if_rows_under:100",
}

NODE_SPEC = register_node(
    NodeSpec(
        type="db_write",
        kind="block",
        version=1,
        category="data",
        display_name="Write to database",
        description="Runs a single UPDATE or INSERT against the connected database.",
        side_effects="writes_database",
        config_model=DbWriteConfig,
        output_model=DbWriteOutput,
        example=DB_WRITE_EXAMPLE,
    )
)


def _format_reasons(reasons: tuple[Any, ...]) -> str:
    if not reasons:
        return "blocked by policy"
    return "; ".join(f"{r.rule}: {r.message}" for r in reasons)


@dataclass(frozen=True)
class _Proposal:
    """`ctx.db.create_write_approval` only reads `.decision`/`.validated`/`.preview`; this local
    shim lets `_apply` re-propose a fresh approval (R6.2) without importing the engine's own
    `WriteProposal` type (nodes must not import `core.engine.dbcontext`)."""

    decision: Any
    validated: ValidatedWriteSQL
    preview: WritePreview


def _fingerprint(validated: ValidatedWriteSQL, preview: WritePreview) -> str:
    """R6: statement hash + parameter hash + the preview's `key_set_hash`, so a changed preview
    (R6.2) always produces a fresh `ctx.side_effect` key rather than colliding with the stale
    attempt's."""
    raw = "|".join(
        [
            validated.normalized_sql,
            json.dumps(validated.params, sort_keys=True, default=str, separators=(",", ":")),
            preview.key_set_hash,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class DbWriteBlock:
    type = "db_write"
    version = 1
    config_schema: builtins.type[BaseModel] = DbWriteConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        assert isinstance(config, DbWriteConfig)
        resolved_params = _resolve_params(config.params, inputs)

        if ctx.signal is None:
            proposal = await ctx.db.propose_write(
                config.sql, resolved_params, node_approval_mode=config.approval
            )
            return await self._act_on_decision(ctx, config, proposal, approval_id=None)

        signal = ctx.signal
        if signal.get("timeout"):
            raise PolicyBlocked("approval expired", code="approval_expired")

        decision = signal.get("decision")
        if decision == "reject":
            raise PolicyBlocked(
                str(signal.get("reason") or "approval rejected"), code="approval_rejected"
            )
        if decision == "approve":
            approval_id = signal["approval_id"]
            approval = await ctx.db.get_approval(approval_id)
            validated, preview = ctx.db.validated_from_approval(approval)
            return await self._apply(ctx, config, validated, preview, approval_id=approval_id)
        raise PolicyBlocked(f"unexpected signal: {signal!r}", code="internal_error")

    async def _act_on_decision(
        self, ctx: StepContext, config: DbWriteConfig, proposal: Any, *, approval_id: str | None
    ) -> StepResult:
        decision = proposal.decision
        if decision.result == "block":
            raise PolicyBlocked(_format_reasons(decision.reasons), code="policy_blocked")
        if decision.result == "approve":
            if ctx.run.mode == "practice":
                # SPEC-012 R6: practice mode auto-grants rather than suspending for a human.
                approval = await ctx.db.create_auto_write_approval(proposal=proposal)
                return await self._apply(
                    ctx, config, proposal.validated, proposal.preview, approval_id=approval.id
                )
            settings = get_settings()
            approval = await ctx.db.create_write_approval(
                proposal=proposal, timeout_seconds=settings.approval_default_timeout_seconds
            )
            await ctx.suspend(
                "approval", approval.id, timeout=settings.approval_default_timeout_seconds
            )
            raise AssertionError("unreachable: ctx.suspend always raises")
        return await self._apply(
            ctx, config, proposal.validated, proposal.preview, approval_id=approval_id
        )

    async def _apply(
        self,
        ctx: StepContext,
        config: DbWriteConfig,
        validated: ValidatedWriteSQL,
        preview: WritePreview,
        *,
        approval_id: str | None,
        attempt: int = 0,
    ) -> StepResult:
        if attempt >= MAX_CONFLICT_RETRIES:
            raise PolicyBlocked(
                "the affected rows kept changing between preview and apply", code="policy_blocked"
            )

        fingerprint = _fingerprint(validated, preview)

        async def fn() -> Any:
            return await ctx.db.apply_write(validated, preview)

        async def reconcile(side_effect: Any) -> Any:
            return await ctx.db.reconcile_write(side_effect)

        result = await ctx.side_effect("db_write", fingerprint, fn, reconcile=reconcile)

        if result.get("conflict"):
            new_preview = WritePreview.model_validate(result["preview"])
            new_decision = await ctx.db.reevaluate_write(
                validated, new_preview, node_approval_mode=config.approval
            )
            if new_decision.result == "block":
                raise PolicyBlocked(_format_reasons(new_decision.reasons), code="policy_blocked")
            if new_decision.result == "approve":
                if approval_id is not None:
                    await ctx.db.mark_approval_superseded(approval_id)
                new_proposal = _Proposal(
                    decision=new_decision, validated=validated, preview=new_preview
                )
                if ctx.run.mode == "practice":
                    new_approval = await ctx.db.create_auto_write_approval(proposal=new_proposal)
                    return await self._apply(
                        ctx,
                        config,
                        validated,
                        new_preview,
                        approval_id=new_approval.id,
                        attempt=attempt + 1,
                    )
                settings = get_settings()
                new_approval = await ctx.db.create_write_approval(
                    proposal=new_proposal,
                    timeout_seconds=settings.approval_default_timeout_seconds,
                )
                await ctx.suspend(
                    "approval",
                    new_approval.id,
                    timeout=settings.approval_default_timeout_seconds,
                )
                raise AssertionError("unreachable: ctx.suspend always raises")
            # allow: retry with the fresh preview (a new fingerprint, so this is a genuinely new
            # exactly-once attempt, never a repeat of the stale one).
            return await self._apply(
                ctx, config, validated, new_preview, approval_id=approval_id, attempt=attempt + 1
            )

        output = DbWriteOutput(
            affected_rows=result["affected_rows"], undo_ref=result.get("undo_step_id")
        )
        return StepResult(output=output.model_dump())


def _resolve_params(params: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
    resolved: dict[str, Any] = {}
    for key, value in params.items():
        path_text = is_path_ref(value)
        if path_text is None:
            resolved[key] = value
            continue
        ast = expressions.parse(path_text)
        resolved[key] = expressions.evaluate(ast, inputs)
    return resolved


_: Block = DbWriteBlock()
