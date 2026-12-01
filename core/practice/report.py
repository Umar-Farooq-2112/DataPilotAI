"""Practice report assembly (R7): built once, at run end, from steps, approvals, cost entries and
the write undo log — all still in the platform database after the scratch copy itself is gone, so
`GET /v1/runs/{id}/practice-report` keeps working after cleanup (R7/AC12).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.db_gateway.models import UndoLogEntry
from core.engine.models import Run, Step
from core.llm_gateway.models import CostEntry
from core.policy.models import Approval

MAX_CHANGED_ROWS_PER_TABLE = 200
MAX_MESSAGES = 50


async def build_report(session: AsyncSession, run: Run) -> dict[str, Any]:
    steps = (await session.execute(select(Step).where(Step.run_id == run.id))).scalars().all()
    approvals = (
        (await session.execute(select(Approval).where(Approval.run_id == run.id))).scalars().all()
    )
    cost_entries = (
        (await session.execute(select(CostEntry).where(CostEntry.run_id == run.id))).scalars().all()
    )
    undo_entries: Sequence[UndoLogEntry] = []
    if steps:
        undo_entries = (
            (
                await session.execute(
                    select(UndoLogEntry).where(
                        UndoLogEntry.step_id.in_([s.id for s in steps])
                    )
                )
            )
            .scalars()
            .all()
        )

    failing_step = next((s for s in steps if s.status == "failed"), None)
    failed = run.status == "failed" or failing_step is not None
    verdict = "would_fail" if failed else "would_succeed"

    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    counts_by_table: dict[str, int] = {}
    truncated_by_table: dict[str, bool] = {}
    for entry in undo_entries:
        rows = rows_by_table.setdefault(entry.table_name, [])
        counts_by_table[entry.table_name] = counts_by_table.get(entry.table_name, 0) + 1
        if len(rows) < MAX_CHANGED_ROWS_PER_TABLE:
            rows.append(
                {
                    "primary_key": entry.primary_key,
                    "before": entry.before,
                    "after": entry.after,
                }
            )
        else:
            truncated_by_table[entry.table_name] = True

    messages: list[dict[str, Any]] = []
    for step in steps:
        if step.node_type != "notify":
            continue
        output = step.output or {}
        if output.get("delivery_status") != "captured":
            continue
        messages.append(
            {
                "step_id": step.id,
                "channel": output.get("channel"),
                "recipients": output.get("recipients"),
                "title": output.get("rendered_title"),
                "message": output.get("rendered_message"),
            }
        )
    messages_truncated = len(messages) > MAX_MESSAGES
    messages = messages[:MAX_MESSAGES]

    model_calls = [
        {
            "step_id": c.step_id,
            "purpose": c.purpose,
            "provider": c.provider,
            "model": c.model,
            "tokens_in": c.tokens_in,
            "tokens_out": c.tokens_out,
            "cached_tokens": c.cached_tokens,
            "usd": float(c.usd),
        }
        for c in cost_entries
    ]

    approvals_required = [
        {
            "id": a.id,
            "step_id": a.step_id,
            "action_kind": a.action.get("kind") if isinstance(a.action, dict) else None,
        }
        for a in approvals
        if a.decided_by == "system:practice"
    ]

    policy_blocks = [
        {"step_id": s.id, "node_id": s.node_id, "error": s.error}
        for s in steps
        if s.status == "failed" and "polic" in (s.error or "")
    ]

    warnings: list[dict[str, Any]] = []
    prep_step = next((s for s in steps if s.node_type == "_practice_prepare"), None)
    if prep_step is not None and prep_step.output:
        warnings.extend(prep_step.output.get("warnings", []))

    for_each_steps = [s for s in steps if s.node_type == "for_each" and s.output]
    for fe in for_each_steps:
        estimated_total = (fe.output or {}).get("estimated_total")
        if estimated_total is None:
            continue
        observed = len((fe.output or {}).get("items", []))
        warnings.append(
            {
                "kind": "limited_items",
                "node_id": fe.node_id,
                "detail": (
                    f"only the first {observed} of {estimated_total} items were processed "
                    "(limit_items); counts above are an estimate scaled to the full item count"
                ),
                "observed": observed,
                "estimated_total": estimated_total,
            }
        )

    duration_seconds = None
    if run.started_at is not None and run.ended_at is not None:
        duration_seconds = (run.ended_at - run.started_at).total_seconds()

    return {
        "verdict": verdict,
        "failing_step_id": failing_step.id if failing_step is not None else None,
        "failing_error": failing_step.error if failing_step is not None else None,
        "duration_seconds": duration_seconds,
        "cost_usd": float(run.cost_usd) + sum(float(s.cost_usd) for s in steps),
        "model_calls": model_calls,
        "writes": {
            "counts_by_table": counts_by_table,
            "rows_by_table": rows_by_table,
            "truncated_by_table": truncated_by_table,
        },
        "messages": messages,
        "messages_truncated": messages_truncated,
        "approvals_required": approvals_required,
        "policy_blocks": policy_blocks,
        "warnings": warnings,
    }


__all__ = ["build_report"]
