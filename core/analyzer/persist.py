"""`kb_persist` (SPEC-008 R9): matches this analysis's candidate items against the previous
analysis's `knowledge_items` (by `(kind, subject)`), applies carry-over, and writes the new
snapshot's items. This module talks to the **platform** database (SQLAlchemy ORM against
`schema_snapshots`/`knowledge_items`), never a customer connection - exactly like
`core/db_gateway/gateway.py` already does for `connections`/`schema_snapshots`; the "only
db_gateway/connectors talk to customer databases" rule is about the connected customer database,
not Datapilot AI's own platform Postgres.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from core.analyzer.carryover import (
    PreviousItem,
    carry_over_default,
    carry_over_rule_decision,
    match_previous,
)
from core.analyzer.models import KnowledgeItem
from core.analyzer.models import SchemaSnapshot as SchemaSnapshotRow
from core.common.ids import new_id
from core.common.tenancy import get_tenant_id, tenant_select

Kind = Literal["table_meaning", "column_meaning", "relationship", "rule", "trend"]


def normalize_rule_params(params: dict[str, Any]) -> str:
    canonical = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def rule_subject(table: str, rule_type: str, columns: list[str], params: dict[str, Any]) -> str:
    return f"{table}:{rule_type}:{','.join(columns)}:{normalize_rule_params(params)}"


def table_meaning_subject(table: str) -> str:
    return table


def column_meaning_subject(table: str, column: str) -> str:
    return f"{table}.{column}"


def relationship_subject(
    child_table: str, child_columns: list[str], parent_table: str, parent_columns: list[str]
) -> str:
    return f"{child_table}({','.join(child_columns)})->{parent_table}({','.join(parent_columns)})"


def trend_subject(table: str) -> str:
    return table


@dataclass(frozen=True)
class CandidateItem:
    kind: Kind
    subject: str
    title: str
    body: dict[str, Any]
    evidence: dict[str, Any]
    confidence: float
    violation_rate: float | None = None  # rules only; used by carry-over
    support: int | None = None  # rules only
    sample_values_scrubbed: bool = field(default=True, compare=False)


def _as_previous_items(rows: list[KnowledgeItem]) -> list[PreviousItem]:
    return [
        PreviousItem(
            kind=row.kind,
            subject=row.subject,
            status=row.status,  # type: ignore[arg-type]
            decided_by=row.decided_by,
            decided_at=row.decided_at,
            violation_rate=(row.evidence or {}).get("violation_rate"),
            support=(row.evidence or {}).get("support"),
        )
        for row in rows
    ]


async def _load_items_for_snapshot(
    session: AsyncSession, connection_id: str, snapshot_id: str
) -> list[KnowledgeItem]:
    rows = await session.execute(
        tenant_select(KnowledgeItem).where(
            KnowledgeItem.connection_id == connection_id,
            KnowledgeItem.snapshot_id == snapshot_id,
        )
    )
    return list(rows.scalars().all())


async def _load_previous_items(
    session: AsyncSession, connection_id: str, snapshot_id: str
) -> tuple[list[PreviousItem], list[KnowledgeItem]]:
    """The items to carry decisions over from, and (R9 AC-style re-run safety) any rows already
    persisted under `snapshot_id` itself that must be deleted before this run's fresh set is
    inserted.

    `kb_snapshot` reuses the existing `schema_snapshots` row (same `snapshot_id`) whenever the
    schema hash hasn't changed (R1/R9) - deliberately, so an unchanged connection's history stays
    on one snapshot rather than growing a new one every run. That means a manual re-run (nothing
    schema-wise changed) always writes under the SAME `snapshot_id` as last time: a plain re-
    insert would collide on `knowledge_items`'s `(connection_id, kind, subject, snapshot_id)`
    unique constraint - a real bug found end to end re-running analysis on an unchanged schema. The
    fix: carry over from THIS snapshot's own existing rows (so a user's confirm/reject on them
    survives the re-run) and have the caller delete them before inserting the fresh set, instead of
    only ever looking at a different, older snapshot."""
    existing_current = await _load_items_for_snapshot(session, connection_id, snapshot_id)
    if existing_current:
        return _as_previous_items(existing_current), existing_current

    previous_snapshot = (
        (
            await session.execute(
                tenant_select(SchemaSnapshotRow)
                .where(
                    SchemaSnapshotRow.connection_id == connection_id,
                    SchemaSnapshotRow.id != snapshot_id,
                )
                .order_by(SchemaSnapshotRow.taken_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if previous_snapshot is None:
        return [], []
    previous_rows = await _load_items_for_snapshot(session, connection_id, previous_snapshot.id)
    return _as_previous_items(previous_rows), []


def render_summary_markdown(inputs: dict[str, Any]) -> str:
    """SPEC-018 R4: one human-readable markdown document from the upstream analysis nodes'
    outputs already in memory (`kb_persist`'s `inputs`) - pure formatting, no queries. Trend
    top-value lists are left out on purpose: they are raw customer values and may be PII."""
    lines = ["# Analysis summary", "", "## Tables", ""]
    meanings = inputs.get("meanings", {}).get("meanings", [])
    if not meanings:
        lines.append("No tables were analyzed.")
    for entry in meanings:
        table = entry["table_meaning"]
        lines += [
            f"### {entry['table']}",
            "",
            f"- **Role:** {table['role']}",
            f"- **Grain:** {table['grain']}",
            f"- {table['description']}",
            "",
        ]
        for col in entry.get("column_meanings", []):
            pii = " - **PII**" if col["pii"] else ""
            lines.append(f"- `{col['name']}` ({col['semantic_type']}){pii}: {col['description']}")
        lines.append("")

    lines += ["## Relationships", ""]
    relationships = inputs.get("relationships", {}).get("relationships", [])
    for rel in relationships:
        subject = relationship_subject(
            rel["child_table"], rel["child_columns"], rel["parent_table"], rel["parent_columns"]
        )
        lines.append(f"- {subject} (confidence {rel['confidence']:.2f}, {rel['source']})")
    if not relationships:
        lines.append("No relationships found.")

    lines += ["", "## Business rules", ""]
    explained = [r for r in inputs.get("rules", {}).get("rules", []) if r.get("explanation")]
    for rule in explained:
        lines.append(f"- **{rule['table']}** ({', '.join(rule['columns'])}): {rule['explanation']}")
    if not explained:
        lines.append("No business rules found.")

    lines += ["", "## Trends", ""]
    trends = inputs.get("trends", {}).get("trends", [])
    for trend in trends:
        parts = [f"over `{trend['timestamp_column']}`"]
        monthly = trend.get("monthly_counts") or []
        if monthly:
            last = monthly[-1]
            parts.append(f"{last['value']:g} rows in the month of {last['period']}")
        for label, key in (
            ("month over month", "growth_month_over_month_pct"),
            ("week over week", "growth_week_over_week_pct"),
        ):
            if trend.get(key) is not None:
                parts.append(f"{trend[key]:+.1f}% {label}")
        if trend.get("approximate"):
            parts.append("approximate (sampled)")
        lines.append(f"- **{trend['table']}**: {'; '.join(parts)}")
    if not trends:
        lines.append("No trends computed.")

    return "\n".join(lines).rstrip() + "\n"


async def persist_knowledge_map(
    session: AsyncSession,
    *,
    connection_id: str,
    snapshot_id: str,
    candidates: list[CandidateItem],
    summary_markdown: str | None = None,
) -> dict[str, int]:
    """Writes one `knowledge_items` row per candidate for `snapshot_id`, applying carry-over
    against the connection's previous snapshot, and stores `summary_markdown` on the snapshot
    row (SPEC-018 R4). Returns counts by final status."""
    previous_items, stale_current_rows = await _load_previous_items(
        session, connection_id, snapshot_id
    )
    for row in stale_current_rows:
        await session.delete(row)
    if stale_current_rows:
        await session.flush()  # the deletes must land before this run's inserts, same unique key
    counts = {"suggested": 0, "confirmed": 0, "rejected": 0}

    for candidate in candidates:
        previous = match_previous(previous_items, candidate.kind, candidate.subject)
        body = dict(candidate.body)
        decided_by: str | None = None
        decided_at = None
        if previous is None:
            status = "suggested"
        elif candidate.kind == "rule":
            status, previous_decision = carry_over_rule_decision(
                previous,
                new_violation_rate=candidate.violation_rate or 0.0,
                new_support=candidate.support or 0,
            )
            if previous_decision is not None:
                body["previous_decision"] = previous_decision
            else:
                decided_by, decided_at = previous.decided_by, previous.decided_at
        else:
            status, _ = carry_over_default(previous)
            decided_by, decided_at = previous.decided_by, previous.decided_at

        session.add(
            KnowledgeItem(
                id=new_id("ki"),
                tenant_id=get_tenant_id(),
                connection_id=connection_id,
                snapshot_id=snapshot_id,
                kind=candidate.kind,
                subject=candidate.subject,
                title=candidate.title,
                body=body,
                evidence=candidate.evidence,
                confidence=candidate.confidence,
                status=status,
                decided_by=decided_by,
                decided_at=decided_at,
            )
        )
        counts[status] = counts.get(status, 0) + 1

    if summary_markdown is not None:
        snapshot = (
            (
                await session.execute(
                    tenant_select(SchemaSnapshotRow).where(SchemaSnapshotRow.id == snapshot_id)
                )
            )
            .scalars()
            .first()
        )
        if snapshot is not None:
            snapshot.summary_markdown = summary_markdown

    await session.flush()
    return counts


__all__ = [
    "Kind",
    "CandidateItem",
    "normalize_rule_params",
    "rule_subject",
    "table_meaning_subject",
    "column_meaning_subject",
    "relationship_subject",
    "trend_subject",
    "render_summary_markdown",
    "persist_knowledge_map",
]
