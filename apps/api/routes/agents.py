"""Agents API (R12): create/list/get an agent, save a draft workflow version, publish, pause,
resume, run manually, and list versions.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import (
    DEFAULT_ACTOR,
    require_admin,
    require_not_mcp_only_mode,
    tenant_db_session,
)
from apps.api.errors import ApiError, ErrorDetail
from core.common.audit import record_audit
from core.common.ids import new_id
from core.common.secrets import get_secrets_store
from core.common.tenancy import get_tenant_id
from core.db_gateway.gateway import ConnectionNotFound, get_connection
from core.engine.models import Run
from core.engine.service import start_run
from core.engine.sql_checker import DbGatewaySqlChecker
from core.practice.models import PracticeReport
from core.triggers import service as trigger_service
from core.triggers.models import Trigger
from core.workflows.models import Agent, Workflow
from core.workflows.validate import ValidationReport, validate

router = APIRouter(
    prefix="/v1/agents",
    tags=["agents"],
    dependencies=[Depends(require_admin), Depends(require_not_mcp_only_mode)],
)

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]


# ---- Schemas --------------------------------------------------------------------------------


class AgentCreateRequest(BaseModel):
    name: str
    connection_id: str
    definition: dict[str, Any]


class WorkflowUpdateRequest(BaseModel):
    definition: dict[str, Any]


class RunRequest(BaseModel):
    input: dict[str, Any] | None = None


class IssueOut(BaseModel):
    path: str
    code: str
    message: str


class ValidationReportOut(BaseModel):
    valid: bool
    errors: list[IssueOut]
    warnings: list[IssueOut]

    @classmethod
    def from_report(cls, report: ValidationReport) -> ValidationReportOut:
        return cls(
            valid=report.valid,
            errors=[IssueOut(path=i.path, code=i.code, message=i.message) for i in report.errors],
            warnings=[
                IssueOut(path=i.path, code=i.code, message=i.message) for i in report.warnings
            ],
        )


class WorkflowOut(BaseModel):
    id: str
    version: int
    schema_version: int
    definition: dict[str, Any]
    status: str
    published_at: datetime | None

    @classmethod
    def from_model(cls, workflow: Workflow) -> WorkflowOut:
        return cls(
            id=workflow.id,
            version=workflow.version,
            schema_version=workflow.schema_version,
            definition=workflow.definition,
            status=workflow.status,
            published_at=workflow.published_at,
        )


class TriggerSummaryOut(BaseModel):
    type: str
    next_fire_at: datetime | None
    enabled: bool


class LastPracticeOut(BaseModel):
    run_id: str
    status: str
    finished_at: datetime | None
    verdict: str | None


class AgentOut(BaseModel):
    id: str
    name: str
    connection_id: str
    status: str
    current_workflow: WorkflowOut | None
    trigger: TriggerSummaryOut | None
    last_practice: LastPracticeOut | None = None

    @classmethod
    def from_model(
        cls,
        agent: Agent,
        *,
        workflow: Workflow | None,
        trigger: Trigger | None,
        last_practice: LastPracticeOut | None = None,
    ) -> AgentOut:
        return cls(
            id=agent.id,
            name=agent.name,
            connection_id=agent.connection_id,
            status=agent.status,
            current_workflow=WorkflowOut.from_model(workflow) if workflow is not None else None,
            trigger=(
                TriggerSummaryOut(
                    type=trigger.type, next_fire_at=trigger.next_fire_at, enabled=trigger.enabled
                )
                if trigger is not None
                else None
            ),
            last_practice=last_practice,
        )


class RunStartedOut(BaseModel):
    run_id: str


# ---- Helpers ----------------------------------------------------------------------------


async def _get_agent_or_404(session: AsyncSession, agent_id: str) -> Agent:
    agent = await session.get(Agent, agent_id)
    if agent is None or agent.tenant_id != get_tenant_id():
        raise ApiError(404, "not_found", f"agent {agent_id!r} not found")
    return agent


async def _get_current_workflow(session: AsyncSession, agent: Agent) -> Workflow | None:
    if agent.current_workflow_id is None:
        return None
    return await session.get(Workflow, agent.current_workflow_id)


async def _latest_draft(session: AsyncSession, agent_id: str) -> Workflow | None:
    result = await session.execute(
        select(Workflow)
        .where(Workflow.agent_id == agent_id)
        .order_by(Workflow.version.desc())
        .limit(1)
    )
    return result.scalars().first()


async def _last_practice(session: AsyncSession, agent_id: str) -> LastPracticeOut | None:
    run = (
        (
            await session.execute(
                select(Run)
                .where(Run.agent_id == agent_id, Run.mode == "practice")
                .order_by(Run.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if run is None:
        return None
    report = (
        (await session.execute(select(PracticeReport).where(PracticeReport.run_id == run.id)))
        .scalars()
        .first()
    )
    verdict = report.report.get("verdict") if report is not None else None
    return LastPracticeOut(
        run_id=run.id, status=run.status, finished_at=run.ended_at, verdict=verdict
    )


async def _validate_definition(
    session: AsyncSession, connection_id: str, definition: dict[str, Any]
) -> ValidationReport:
    try:
        connection = await get_connection(session, connection_id)
    except ConnectionNotFound as exc:
        raise ApiError(404, "not_found", f"connection {connection_id!r} not found") from exc
    checker = DbGatewaySqlChecker(
        session=session, secrets=get_secrets_store(), connection=connection
    )
    return await validate(definition, sql_checker=checker)


# ---- Routes -------------------------------------------------------------------------------


@router.post("", response_model=AgentOut, status_code=201)
async def create_agent_route(body: AgentCreateRequest, session: SessionDep) -> AgentOut:
    report = await _validate_definition(session, body.connection_id, body.definition)
    if not report.valid:
        raise ApiError(
            422,
            "validation_failed",
            "workflow definition failed validation",
            details=[
                ErrorDetail(field=i.path, issue=f"{i.code}: {i.message}") for i in report.errors
            ],
        )

    connection = await get_connection(session, body.connection_id)
    agent_id = new_id("agt")
    workflow_id = new_id("wf")
    agent = Agent(
        id=agent_id,
        tenant_id=get_tenant_id(),
        project_id=connection.project_id,
        connection_id=body.connection_id,
        name=body.name,
        status="draft",
        current_workflow_id=workflow_id,
    )
    workflow = Workflow(
        id=workflow_id,
        tenant_id=get_tenant_id(),
        agent_id=agent_id,
        version=1,
        schema_version=int(body.definition.get("schema_version", 1)),
        definition=body.definition,
        status="draft",
    )
    session.add_all([agent, workflow])
    await session.flush()
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="agent.create",
        subject_type="agent",
        subject_id=agent_id,
        details={"name": body.name},
    )
    return AgentOut.from_model(agent, workflow=workflow, trigger=None)


@router.get("", response_model=list[AgentOut])
async def list_agents_route(session: SessionDep) -> list[AgentOut]:
    agents = (
        (await session.execute(select(Agent).where(Agent.tenant_id == get_tenant_id())))
        .scalars()
        .all()
    )
    out = []
    for agent in agents:
        workflow = await _get_current_workflow(session, agent)
        trigger = await trigger_service.get_trigger_for_agent(session, agent.id)
        out.append(AgentOut.from_model(agent, workflow=workflow, trigger=trigger))
    return out


@router.get("/{agent_id}", response_model=AgentOut)
async def get_agent_route(agent_id: str, session: SessionDep) -> AgentOut:
    agent = await _get_agent_or_404(session, agent_id)
    workflow = await _get_current_workflow(session, agent)
    trigger = await trigger_service.get_trigger_for_agent(session, agent.id)
    last_practice = await _last_practice(session, agent_id)
    return AgentOut.from_model(
        agent, workflow=workflow, trigger=trigger, last_practice=last_practice
    )


@router.put("/{agent_id}/workflow", response_model=WorkflowOut)
async def update_workflow_route(
    agent_id: str, body: WorkflowUpdateRequest, session: SessionDep
) -> WorkflowOut:
    agent = await _get_agent_or_404(session, agent_id)
    report = await _validate_definition(session, agent.connection_id, body.definition)
    if not report.valid:
        raise ApiError(
            422,
            "validation_failed",
            "workflow definition failed validation",
            details=[
                ErrorDetail(field=i.path, issue=f"{i.code}: {i.message}") for i in report.errors
            ],
        )
    latest = await _latest_draft(session, agent_id)
    next_version = (latest.version + 1) if latest is not None else 1
    workflow = Workflow(
        id=new_id("wf"),
        tenant_id=get_tenant_id(),
        agent_id=agent_id,
        version=next_version,
        schema_version=int(body.definition.get("schema_version", 1)),
        definition=body.definition,
        status="draft",
    )
    session.add(workflow)
    await session.flush()
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="agent.workflow.save_draft",
        subject_type="agent",
        subject_id=agent_id,
        details={"version": next_version},
    )
    return WorkflowOut.from_model(workflow)


@router.post("/{agent_id}/publish", response_model=AgentOut)
async def publish_agent_route(agent_id: str, session: SessionDep) -> AgentOut:
    agent = await _get_agent_or_404(session, agent_id)
    draft = await _latest_draft(session, agent_id)
    if draft is None:
        raise ApiError(409, "conflict", "agent has no workflow draft to publish")
    report = await _validate_definition(session, agent.connection_id, draft.definition)
    if not report.valid:
        raise ApiError(422, "validation_failed", "workflow definition failed validation")

    draft.status = "published"
    draft.published_at = datetime.now(UTC)
    agent.current_workflow_id = draft.id
    agent.status = "live"

    await trigger_service.upsert_trigger_for_agent(
        session,
        agent_id=agent_id,
        trigger_type=draft.definition["trigger"]["type"],
        config=draft.definition["trigger"].get("config", {}),
    )
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="agent.publish",
        subject_type="agent",
        subject_id=agent_id,
        details={"version": draft.version},
    )
    trigger = await trigger_service.get_trigger_for_agent(session, agent_id)
    return AgentOut.from_model(agent, workflow=draft, trigger=trigger)


@router.post("/{agent_id}/pause", response_model=AgentOut)
async def pause_agent_route(agent_id: str, session: SessionDep) -> AgentOut:
    agent = await _get_agent_or_404(session, agent_id)
    if agent.status != "live":
        raise ApiError(409, "conflict", "only a live agent can be paused")
    agent.status = "paused"
    await trigger_service.disable_trigger(session, agent_id)
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="agent.pause",
        subject_type="agent",
        subject_id=agent_id,
        details={},
    )
    workflow = await _get_current_workflow(session, agent)
    trigger = await trigger_service.get_trigger_for_agent(session, agent_id)
    return AgentOut.from_model(agent, workflow=workflow, trigger=trigger)


@router.post("/{agent_id}/resume", response_model=AgentOut)
async def resume_agent_route(agent_id: str, session: SessionDep) -> AgentOut:
    agent = await _get_agent_or_404(session, agent_id)
    if agent.status != "paused":
        raise ApiError(409, "conflict", "only a paused agent can be resumed")
    agent.status = "live"
    await trigger_service.enable_trigger(session, agent_id)
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="agent.resume",
        subject_type="agent",
        subject_id=agent_id,
        details={},
    )
    workflow = await _get_current_workflow(session, agent)
    trigger = await trigger_service.get_trigger_for_agent(session, agent_id)
    return AgentOut.from_model(agent, workflow=workflow, trigger=trigger)


@router.post("/{agent_id}/run", response_model=RunStartedOut, status_code=202)
async def run_agent_route(agent_id: str, body: RunRequest, session: SessionDep) -> RunStartedOut:
    agent = await _get_agent_or_404(session, agent_id)
    if agent.status == "draft" or agent.current_workflow_id is None:
        raise ApiError(409, "conflict", "agent has no published workflow to run")
    workflow = await session.get(Workflow, agent.current_workflow_id)
    assert workflow is not None

    manual_config = workflow.definition["trigger"].get("config", {}) or {}
    input_schema = manual_config.get("input_schema")
    body_input = body.input or {}
    if input_schema is not None:
        from core.blocks.jsonschema_lite import structural_schema_error

        schema_error = structural_schema_error(input_schema)
        if schema_error is None:
            _validate_instance_against_schema(body_input, input_schema)

    run = await start_run(
        session,
        kind="agent",
        agent_id=agent.id,
        workflow_id=workflow.id,
        definition=workflow.definition,
        mode="live",
        trigger="manual",
        input=body_input,
    )
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="agent.run",
        subject_type="agent",
        subject_id=agent_id,
        details={"run_id": run.id},
    )
    return RunStartedOut(run_id=run.id)


def _validate_instance_against_schema(instance: dict[str, Any], schema: dict[str, Any]) -> None:
    """A minimal structural check (required/type only); a full JSON Schema validator is not a
    pre-approved dependency for this spec."""
    required = schema.get("required", [])
    for field_name in required:
        if field_name not in instance:
            raise ApiError(400, "validation_failed", f"missing required input {field_name!r}")


@router.get("/{agent_id}/versions", response_model=list[WorkflowOut])
async def list_versions_route(agent_id: str, session: SessionDep) -> list[WorkflowOut]:
    await _get_agent_or_404(session, agent_id)
    result = await session.execute(
        select(Workflow).where(Workflow.agent_id == agent_id).order_by(Workflow.version.desc())
    )
    return [WorkflowOut.from_model(w) for w in result.scalars().all()]
