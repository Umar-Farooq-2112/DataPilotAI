"""Knowledge map API (SPEC-008 R10): analyze a connection, read the knowledge map summary, list
and edit knowledge items.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import DEFAULT_ACTOR, require_admin, tenant_db_session
from apps.api.errors import ApiError
from core.analyzer.models import KnowledgeItem
from core.analyzer.models import SchemaSnapshot as SchemaSnapshotRow
from core.analyzer.rules.models import InvalidRuleParams, RuleType, validate_rule_params
from core.analyzer.workflow import build_analysis_workflow
from core.common.audit import record_audit
from core.common.ids import new_id
from core.common.tenancy import get_tenant_id, tenant_select
from core.db_gateway import gateway
from core.db_gateway.gateway import ConnectionNotFound
from core.engine import service as engine_service
from core.engine.models import Run

router = APIRouter(tags=["knowledge-map"], dependencies=[Depends(require_admin)])

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]

SamplePolicy = Literal["stats_only", "masked_pii", "raw"]


# ---- Schemas --------------------------------------------------------------------------------


class AnalyzeRequest(BaseModel):
    sample_policy: SamplePolicy | None = None
    include_tables: list[str] | None = None
    exclude_tables: list[str] | None = None


class RunStartedOut(BaseModel):
    run_id: str


class KnowledgeMapSummaryOut(BaseModel):
    snapshot_id: str | None
    snapshot_taken_at: datetime | None
    last_run_id: str | None
    last_run_status: str | None
    last_run_cost_usd: float | None
    counts_by_kind_status: dict[str, dict[str, int]]


class KnowledgeItemOut(BaseModel):
    id: str
    connection_id: str
    snapshot_id: str | None
    kind: str
    subject: str
    title: str
    body: dict[str, Any]
    evidence: dict[str, Any]
    confidence: float
    status: str
    edited_by_user: bool
    decided_by: str | None
    decided_at: datetime | None

    @classmethod
    def from_model(cls, row: KnowledgeItem) -> KnowledgeItemOut:
        return cls(
            id=row.id,
            connection_id=row.connection_id,
            snapshot_id=row.snapshot_id,
            kind=row.kind,
            subject=row.subject,
            title=row.title,
            body=row.body,
            evidence=row.evidence,
            confidence=float(row.confidence),
            status=row.status,
            edited_by_user=row.edited_by_user,
            decided_by=row.decided_by,
            decided_at=row.decided_at,
        )


class KnowledgeItemListOut(BaseModel):
    items: list[KnowledgeItemOut]
    next_cursor: str | None


class KnowledgeItemPatchRequest(BaseModel):
    status: Literal["confirmed", "rejected"] | None = None
    edits: dict[str, Any] | None = None


class BulkConfirmRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    status: Literal["confirmed", "rejected"]


class BulkConfirmOut(BaseModel):
    updated: int


# ---- Helpers ----------------------------------------------------------------------------------


async def _get_connection_or_404(session: AsyncSession, connection_id: str) -> Any:
    try:
        return await gateway.get_connection(session, connection_id)
    except ConnectionNotFound as exc:
        raise ApiError(404, "not_found", f"connection {connection_id!r} not found") from exc


async def _get_item_or_404(session: AsyncSession, item_id: str) -> KnowledgeItem:
    result = await session.execute(tenant_select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalars().first()
    if item is None:
        raise ApiError(404, "not_found", f"knowledge item {item_id!r} not found")
    return item


# ---- Routes ---------------------------------------------------------------------------------


@router.post(
    "/v1/connections/{connection_id}/analyze", response_model=RunStartedOut, status_code=202
)
async def analyze_connection_route(
    connection_id: str, body: AnalyzeRequest, session: SessionDep
) -> RunStartedOut:
    await _get_connection_or_404(session, connection_id)

    existing = (
        await session.execute(
            select(Run.id).where(
                Run.tenant_id == get_tenant_id(),
                Run.kind == "analysis",
                Run.subject_type == "connection",
                Run.subject_id == connection_id,
                Run.status.in_(("queued", "running", "waiting_approval")),
            )
        )
    ).first()
    if existing is not None:
        raise ApiError(409, "conflict", "an analysis is already queued or running")

    trigger_input: dict[str, Any] = {"connection_id": connection_id}
    if body.sample_policy is not None:
        trigger_input["sample_policy"] = body.sample_policy
    if body.include_tables is not None:
        trigger_input["include_tables"] = body.include_tables
    if body.exclude_tables is not None:
        trigger_input["exclude_tables"] = body.exclude_tables

    run = await engine_service.start_run(
        session,
        kind="analysis",
        definition=build_analysis_workflow(),
        mode="live",
        trigger="manual",
        input=trigger_input,
        subject=("connection", connection_id),
    )
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="connection.analyze",
        subject_type="connection",
        subject_id=connection_id,
        details={"run_id": run.id},
    )
    return RunStartedOut(run_id=run.id)


@router.get("/v1/connections/{connection_id}/knowledge-map", response_model=KnowledgeMapSummaryOut)
async def knowledge_map_summary_route(
    connection_id: str, session: SessionDep
) -> KnowledgeMapSummaryOut:
    await _get_connection_or_404(session, connection_id)

    snapshot = (
        (
            await session.execute(
                tenant_select(SchemaSnapshotRow)
                .where(SchemaSnapshotRow.connection_id == connection_id)
                .order_by(SchemaSnapshotRow.taken_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )

    last_run = (
        (
            await session.execute(
                select(Run)
                .where(
                    Run.tenant_id == get_tenant_id(),
                    Run.kind == "analysis",
                    Run.subject_type == "connection",
                    Run.subject_id == connection_id,
                )
                .order_by(Run.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )

    counts_rows = await session.execute(
        select(KnowledgeItem.kind, KnowledgeItem.status, func.count(KnowledgeItem.id))
        .where(
            KnowledgeItem.tenant_id == get_tenant_id(),
            KnowledgeItem.connection_id == connection_id,
            KnowledgeItem.snapshot_id == (snapshot.id if snapshot else None),
        )
        .group_by(KnowledgeItem.kind, KnowledgeItem.status)
    )
    counts: dict[str, dict[str, int]] = {}
    for kind, status_value, count in counts_rows:
        counts.setdefault(kind, {})[status_value] = count

    return KnowledgeMapSummaryOut(
        snapshot_id=snapshot.id if snapshot else None,
        snapshot_taken_at=snapshot.taken_at if snapshot else None,
        last_run_id=last_run.id if last_run else None,
        last_run_status=last_run.status if last_run else None,
        last_run_cost_usd=float(last_run.cost_usd) if last_run else None,
        counts_by_kind_status=counts,
    )


@router.get("/v1/knowledge-items", response_model=KnowledgeItemListOut)
async def list_knowledge_items_route(
    session: SessionDep,
    connection_id: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    subject: str | None = None,
    search: str | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> KnowledgeItemListOut:
    stmt = tenant_select(KnowledgeItem)
    if connection_id is not None:
        stmt = stmt.where(KnowledgeItem.connection_id == connection_id)
    if kind is not None:
        stmt = stmt.where(KnowledgeItem.kind == kind)
    if status is not None:
        stmt = stmt.where(KnowledgeItem.status == status)
    if subject is not None:
        stmt = stmt.where(KnowledgeItem.subject == subject)
    if search is not None:
        stmt = stmt.where(KnowledgeItem.title.ilike(f"%{search}%"))
    if cursor is not None:
        stmt = stmt.where(KnowledgeItem.id > cursor)
    stmt = stmt.order_by(KnowledgeItem.id).limit(limit + 1)

    rows = (await session.execute(stmt)).scalars().all()
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = page[-1].id if has_more else None
    return KnowledgeItemListOut(
        items=[KnowledgeItemOut.from_model(r) for r in page], next_cursor=next_cursor
    )


@router.get("/v1/knowledge-items/{item_id}", response_model=KnowledgeItemOut)
async def get_knowledge_item_route(item_id: str, session: SessionDep) -> KnowledgeItemOut:
    item = await _get_item_or_404(session, item_id)
    return KnowledgeItemOut.from_model(item)


@router.patch("/v1/knowledge-items/{item_id}", response_model=KnowledgeItemOut)
async def patch_knowledge_item_route(
    item_id: str, body: KnowledgeItemPatchRequest, session: SessionDep
) -> KnowledgeItemOut:
    item = await _get_item_or_404(session, item_id)

    if body.edits:
        new_body = dict(item.body)
        new_body.update(
            {k: v for k, v in body.edits.items() if k in ("description", "semantic_type", "pii")}
        )
        if item.kind == "rule":
            if "params" in body.edits:
                rule_type = cast("RuleType", new_body.get("type", item.body.get("type")))
                try:
                    validate_rule_params(rule_type, body.edits["params"])
                except InvalidRuleParams as exc:
                    raise ApiError(422, "validation_failed", str(exc)) from exc
                new_body["params"] = body.edits["params"]
            if "soft" in body.edits:
                new_body["soft"] = body.edits["soft"]
        item.body = new_body
        item.edited_by_user = True

    if body.status is not None:
        item.status = body.status
        item.decided_by = DEFAULT_ACTOR
        item.decided_at = datetime.now(UTC)

    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="knowledge_item.update",
        subject_type="knowledge_item",
        subject_id=item_id,
        details={"status": body.status, "edited": bool(body.edits)},
    )
    return KnowledgeItemOut.from_model(item)


@router.post("/v1/knowledge-items/bulk", response_model=BulkConfirmOut)
async def bulk_update_knowledge_items_route(
    body: BulkConfirmRequest, session: SessionDep
) -> BulkConfirmOut:
    result = await session.execute(
        tenant_select(KnowledgeItem).where(KnowledgeItem.id.in_(body.ids))
    )
    items = result.scalars().all()
    for item in items:
        item.status = body.status
        item.decided_by = DEFAULT_ACTOR
        item.decided_at = datetime.now(UTC)
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="knowledge_item.bulk_update",
        subject_type="knowledge_item",
        subject_id=new_id("ki"),
        details={"count": len(items), "status": body.status},
    )
    return BulkConfirmOut(updated=len(items))


__all__ = ["router"]
