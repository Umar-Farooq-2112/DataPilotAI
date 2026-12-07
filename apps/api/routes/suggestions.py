"""Suggestions and plain-English builder API (SPEC-011 R2/R6/R7/R8)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import (
    DEFAULT_ACTOR,
    require_admin,
    require_not_mcp_only_mode,
    tenant_db_session,
)
from apps.api.errors import ApiError
from core.builder.models import Suggestion
from core.builder.workflow import build_build_workflow, build_suggest_workflow
from core.common.audit import record_audit
from core.common.ids import new_id
from core.common.secrets import get_secrets_store
from core.common.tenancy import get_tenant_id, tenant_select
from core.db_gateway.gateway import ConnectionNotFound, get_connection
from core.engine import service as engine_service
from core.engine.models import Run
from core.engine.sql_checker import DbGatewaySqlChecker
from core.workflows.models import Agent, Workflow
from core.workflows.validate import validate

router = APIRouter(
    tags=["builder"], dependencies=[Depends(require_admin), Depends(require_not_mcp_only_mode)]
)

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]


# ---- Schemas --------------------------------------------------------------------------------


class RunStartedOut(BaseModel):
    run_id: str


class RefreshRequest(BaseModel):
    connection_id: str


class SuggestionOut(BaseModel):
    id: str
    connection_id: str
    kind: str
    title: str
    description: str | None
    rationale: str | None
    status: str
    template_id: str | None
    score: float | None
    evidence: dict[str, Any]
    spec: dict[str, Any] | None
    generated_by: str | None
    built_agent_id: str | None
    knowledge_item_ids: list[str]

    @classmethod
    def from_model(cls, row: Suggestion) -> SuggestionOut:
        return cls(
            id=row.id,
            connection_id=row.connection_id,
            kind=row.kind,
            title=row.title,
            description=row.description,
            rationale=row.rationale,
            status=row.status,
            template_id=row.template_id,
            score=float(row.score) if row.score is not None else None,
            evidence=row.evidence,
            spec=row.spec,
            generated_by=row.generated_by,
            built_agent_id=row.built_agent_id,
            knowledge_item_ids=row.knowledge_item_ids,
        )


class BuildRequest(BaseModel):
    name: str | None = None


class BuildOut(BaseModel):
    suggestion: SuggestionOut
    agent_id: str | None


class GenerateRequest(BaseModel):
    connection_id: str
    request: str = Field(min_length=1, max_length=2_000)
    name: str | None = None


# ---- Helpers ----------------------------------------------------------------------------


async def _get_suggestion_or_404(session: AsyncSession, suggestion_id: str) -> Suggestion:
    result = await session.execute(tenant_select(Suggestion).where(Suggestion.id == suggestion_id))
    suggestion = result.scalars().first()
    if suggestion is None:
        raise ApiError(404, "not_found", f"suggestion {suggestion_id!r} not found")
    return suggestion


async def _get_connection_or_404(session: AsyncSession, connection_id: str) -> Any:
    try:
        return await get_connection(session, connection_id)
    except ConnectionNotFound as exc:
        raise ApiError(404, "not_found", f"connection {connection_id!r} not found") from exc


# ---- Routes: suggestions ------------------------------------------------------------------


@router.post("/v1/suggestions/refresh", response_model=RunStartedOut, status_code=202)
async def refresh_suggestions_route(body: RefreshRequest, session: SessionDep) -> RunStartedOut:
    await _get_connection_or_404(session, body.connection_id)

    existing = (
        await session.execute(
            select(Run.id).where(
                Run.tenant_id == get_tenant_id(),
                Run.kind == "suggest",
                Run.subject_type == "connection",
                Run.subject_id == body.connection_id,
                Run.status.in_(("queued", "running", "waiting_approval")),
            )
        )
    ).first()
    if existing is not None:
        raise ApiError(409, "conflict", "a suggestions refresh is already queued or running")

    run = await engine_service.start_run(
        session,
        kind="suggest",
        definition=build_suggest_workflow(),
        mode="live",
        trigger="manual",
        input={"connection_id": body.connection_id},
        subject=("connection", body.connection_id),
    )
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="suggestions.refresh",
        subject_type="connection",
        subject_id=body.connection_id,
        details={"run_id": run.id},
    )
    return RunStartedOut(run_id=run.id)


@router.get("/v1/suggestions", response_model=list[SuggestionOut])
async def list_suggestions_route(
    session: SessionDep,
    connection_id: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[SuggestionOut]:
    stmt = tenant_select(Suggestion)
    if connection_id is not None:
        stmt = stmt.where(Suggestion.connection_id == connection_id)
    if kind is not None:
        stmt = stmt.where(Suggestion.kind == kind)
    if status is not None:
        stmt = stmt.where(Suggestion.status == status)
    stmt = stmt.order_by(Suggestion.score.desc().nulls_last()).limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [SuggestionOut.from_model(r) for r in rows]


@router.get("/v1/suggestions/{suggestion_id}", response_model=SuggestionOut)
async def get_suggestion_route(suggestion_id: str, session: SessionDep) -> SuggestionOut:
    suggestion = await _get_suggestion_or_404(session, suggestion_id)
    return SuggestionOut.from_model(suggestion)


@router.post("/v1/suggestions/{suggestion_id}/dismiss", response_model=SuggestionOut)
async def dismiss_suggestion_route(suggestion_id: str, session: SessionDep) -> SuggestionOut:
    suggestion = await _get_suggestion_or_404(session, suggestion_id)
    if suggestion.status != "new":
        raise ApiError(409, "conflict", f"suggestion is {suggestion.status!r}, not 'new'")
    suggestion.status = "dismissed"
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="suggestion.dismiss",
        subject_type="suggestion",
        subject_id=suggestion_id,
        details={},
    )
    return SuggestionOut.from_model(suggestion)


@router.post("/v1/suggestions/{suggestion_id}/build", response_model=BuildOut)
async def build_suggestion_route(
    suggestion_id: str, body: BuildRequest, session: SessionDep
) -> BuildOut:
    suggestion = await _get_suggestion_or_404(session, suggestion_id)
    if suggestion.status != "new":
        raise ApiError(409, "conflict", f"suggestion is {suggestion.status!r}, not 'new'")
    if suggestion.spec is None:
        raise ApiError(409, "conflict", "suggestion has no spec to build from")

    connection = await _get_connection_or_404(session, suggestion.connection_id)
    agent_id: str | None = None

    if suggestion.kind == "mcp_tool":
        suggestion.status = "built"
    else:
        checker = DbGatewaySqlChecker(
            session=session, secrets=get_secrets_store(), connection=connection
        )
        report = await validate(suggestion.spec, sql_checker=checker)
        if not report.valid:
            raise ApiError(
                422,
                "validation_failed",
                "the suggestion's workflow no longer validates against this connection",
            )
        agent_id = new_id("agt")
        workflow_id = new_id("wf")
        session.add(
            Agent(
                id=agent_id,
                tenant_id=get_tenant_id(),
                project_id=connection.project_id,
                connection_id=suggestion.connection_id,
                name=body.name or suggestion.title,
                status="draft",
                current_workflow_id=workflow_id,
            )
        )
        session.add(
            Workflow(
                id=workflow_id,
                tenant_id=get_tenant_id(),
                agent_id=agent_id,
                version=1,
                schema_version=int(suggestion.spec.get("schema_version", 1)),
                definition=suggestion.spec,
                status="draft",
            )
        )
        suggestion.status = "built"
        suggestion.built_agent_id = agent_id

    await session.flush()
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="suggestion.build",
        subject_type="suggestion",
        subject_id=suggestion_id,
        details={"agent_id": agent_id},
    )
    return BuildOut(suggestion=SuggestionOut.from_model(suggestion), agent_id=agent_id)


# ---- Routes: plain-English builder (R7/R8) -------------------------------------------------


@router.post("/v1/agents/generate", response_model=RunStartedOut, status_code=202)
async def generate_agent_route(body: GenerateRequest, session: SessionDep) -> RunStartedOut:
    await _get_connection_or_404(session, body.connection_id)

    trigger_input: dict[str, Any] = {"connection_id": body.connection_id, "request": body.request}
    if body.name is not None:
        trigger_input["name"] = body.name

    run = await engine_service.start_run(
        session,
        kind="build",
        definition=build_build_workflow(),
        mode="live",
        trigger="manual",
        input=trigger_input,
        subject=("connection", body.connection_id),
    )
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="agent.generate",
        subject_type="connection",
        subject_id=body.connection_id,
        details={"run_id": run.id},
    )
    return RunStartedOut(run_id=run.id)


__all__ = ["router"]
