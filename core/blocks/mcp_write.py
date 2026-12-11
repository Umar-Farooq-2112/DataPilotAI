"""The `mcp_write` internal node (SPEC-013 R7): the one node behind every MCP write tool call.

Structurally the same SPEC-009 write path as `db_write` (`core/blocks/db_write.py`) - validate,
preview, policy, approve, apply exactly once, undo log - with two MCP-specific differences,
neither of which `db_write` itself should carry:

1. `allowed_tables` restricts the write (and anything it reads) to the calling endpoint's table
   scope, never the connection's whole schema (R6/R7's cross-table isolation).
2. `MCP_WRITE_RULES` replace `DEFAULT_RULES` (SPEC-022 R8): DELETE allowed, no platform
   `RowLimit`; a cap applies only when `mcp_write_row_limit` is set.

`internal=True` (SPEC-007 R14): excluded from `GET /v1/nodes` and rejected in user-authored
workflows; only ever reachable through `core/channels/mcp/execute.py`'s code-built single-node
run definition.

shortcut: this duplicates `db_write.py`'s `_act_on_decision`/`_apply`/fingerprint logic almost
verbatim rather than sharing it, because the two blocks' `config` types are deliberately not in
the same hierarchy (`McpWriteConfig` carries `allowed_tables`, `DbWriteConfig` must not gain a
field user workflows could set) and because `Block.run` implementations are looked up and typed
per concrete config class elsewhere in the engine. If a third write-origin node appears, factor the
shared apply/retry loop out into a helper both call.
"""

from __future__ import annotations

import builtins
import hashlib
import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.connectors.base import ValidatedWriteSQL, WritePreview
from core.engine.errors import PolicyBlocked
from core.policy.rules import MCP_WRITE_RULES

APPROVAL_PATTERN = r"^(auto|always|auto_if_rows_under:\d+)$"
MAX_CONFLICT_RETRIES = 3


class ParamRef(BaseModel):
    """A param filled from the single row an earlier statement wrote (SPEC-022 R6)."""

    model_config = ConfigDict(extra="forbid")

    node: str
    column: str


class McpWriteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    allowed_tables: tuple[str, ...] = Field(default_factory=tuple)
    param_refs: dict[str, ParamRef] = Field(default_factory=dict)
    approval: str = Field(default="always", pattern=APPROVAL_PATTERN)

    @field_validator("approval")
    @classmethod
    def _check_rows_under_range(cls, value: str) -> str:
        if value.startswith("auto_if_rows_under:"):
            n = int(value.split(":", 1)[1])
            if n < 1:
                raise ValueError("auto_if_rows_under:N requires N >= 1")
        return value


class McpWriteOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    affected_rows: int
    undo_ref: str | None = None
    written_keys: list[dict[str, Any]] = Field(default_factory=list)


NODE_SPEC = register_node(
    NodeSpec(
        type="mcp_write",
        kind="block",
        version=1,
        category="data",
        display_name="MCP write tool",
        description=(
            "Runs one MCP write tool statement (INSERT, UPDATE or DELETE), "
            "scoped to the endpoint's tables."
        ),
        side_effects="writes_database",
        config_model=McpWriteConfig,
        output_model=McpWriteOutput,
        example={
            "sql": "UPDATE public.orders SET status = :status WHERE order_id = :order_id",
            "params": {"order_id": "ord_1", "status": "shipped"},
            "allowed_tables": ["public.orders"],
            "approval": "always",
        },
        internal=True,
    )
)


@dataclass(frozen=True)
class _Proposal:
    """`ctx.db.create_write_approval` only reads `.decision`/`.validated`/`.preview`; this local
    shim lets `_apply` re-propose a fresh approval on a write conflict without re-running
    `propose_write`'s validation (the SQL already validated, only the preview changed)."""

    decision: Any
    validated: ValidatedWriteSQL
    preview: WritePreview


def _format_reasons(reasons: tuple[Any, ...]) -> str:
    if not reasons:
        return "blocked by policy"
    return "; ".join(f"{r.rule}: {r.message}" for r in reasons)


def _fingerprint(validated: ValidatedWriteSQL, preview: WritePreview) -> str:
    raw = "|".join(
        [
            validated.normalized_sql,
            json.dumps(validated.params, sort_keys=True, default=str, separators=(",", ":")),
            preview.key_set_hash,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _resolve_params(config: McpWriteConfig, inputs: dict[str, Any]) -> dict[str, Any]:
    """Merge each ref's value from the earlier node's single written row; fail closed otherwise."""
    params = dict(config.params)
    for name, ref in config.param_refs.items():
        keys = (inputs.get(ref.node) or {}).get("written_keys") or []
        if len(keys) != 1 or ref.column not in keys[0]:
            raise PolicyBlocked(
                f"parameter {name!r} needs exactly one row with {ref.column!r} written by "
                f"{ref.node!r}, found {len(keys)}",
                code="ambiguous_step_reference",
            )
        params[name] = keys[0][ref.column]
    return params


class McpWriteBlock:
    type = "mcp_write"
    version = 1
    config_schema: builtins.type[BaseModel] = McpWriteConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        assert isinstance(config, McpWriteConfig)

        if ctx.signal is None:
            proposal = await ctx.db.propose_write(
                config.sql,
                _resolve_params(config, inputs),
                node_approval_mode=config.approval,
                allowed_tables=frozenset(config.allowed_tables),
                rules=MCP_WRITE_RULES,
                allow_delete=True,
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
        self, ctx: StepContext, config: McpWriteConfig, proposal: Any, *, approval_id: str | None
    ) -> StepResult:
        decision = proposal.decision
        if decision.result == "block":
            raise PolicyBlocked(_format_reasons(decision.reasons), code="policy_blocked")
        if decision.result == "approve":
            from core.common.settings import get_settings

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
        config: McpWriteConfig,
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
                validated,
                new_preview,
                node_approval_mode=config.approval,
                rules=MCP_WRITE_RULES,
            )
            if new_decision.result == "block":
                raise PolicyBlocked(_format_reasons(new_decision.reasons), code="policy_blocked")
            if new_decision.result == "approve":
                if approval_id is not None:
                    await ctx.db.mark_approval_superseded(approval_id)
                from core.common.settings import get_settings

                settings = get_settings()
                new_approval = await ctx.db.create_write_approval(
                    proposal=_Proposal(
                        decision=new_decision, validated=validated, preview=new_preview
                    ),
                    timeout_seconds=settings.approval_default_timeout_seconds,
                )
                await ctx.suspend(
                    "approval",
                    new_approval.id,
                    timeout=settings.approval_default_timeout_seconds,
                )
                raise AssertionError("unreachable: ctx.suspend always raises")
            return await self._apply(
                ctx, config, validated, new_preview, approval_id=approval_id, attempt=attempt + 1
            )

        written = await ctx.db.written_keys()
        affected = result["affected_rows"]
        output = McpWriteOutput(
            affected_rows=len(written) if affected is None else affected,
            undo_ref=result.get("undo_step_id"),
            written_keys=written,
        )
        return StepResult(output=output.model_dump())


_: Block = McpWriteBlock()
