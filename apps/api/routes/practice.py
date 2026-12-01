"""Practice runs API (R6/R7): `POST /v1/agents/{id}/practice` starts one, `GET
/v1/runs/{id}/practice-report` reads its report back (survives scratch-copy deletion, R7/AC12).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import DEFAULT_ACTOR, require_admin, tenant_db_session
from apps.api.errors import ApiError
from apps.api.routes.agents import _get_agent_or_404, _get_current_workflow, _latest_draft
from core.common.audit import record_audit
from core.common.settings import get_settings
from core.engine.models import Run
from core.engine.service import start_run
from core.practice.models import PracticeReport

router = APIRouter(tags=["practice"], dependencies=[Depends(require_admin)])

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]


class PracticeRunRequest(BaseModel):
    input: dict[str, Any] | None = None
    limit_items: int | None = Field(default=None, ge=1)
    llm: Literal["real", "fake"] = "real"
    large_table_policy: Literal["fail", "recent"] = "fail"


class PracticeRunStartedOut(BaseModel):
    run_id: str


class PracticeReportOut(BaseModel):
    run_id: str
    report: dict[str, Any]


def _collect_sql_statements(definition: dict[str, Any]) -> list[str]:
    statements: list[str] = []
    for node in definition.get("nodes", []):
        if node.get("type") in ("db_read", "db_write"):
            sql = node.get("config", {}).get("sql")
            if sql:
                statements.append(sql)
    return statements


def splice_practice_prepare(
    definition: dict[str, Any],
    *,
    body: PracticeRunRequest,
    max_tables: int,
    max_rows_per_table: int,
    max_rows_total: int,
) -> dict[str, Any]:
    """R6: a copy of `definition` with an internal `_practice_prepare` node spliced in ahead of
    the workflow's own start node. The node id (`practice_prepare`, no leading underscore) fits
    `NODE_ID_PATTERN`; the registered node *type* (`_practice_prepare`) does not need to. The
    `PRACTICE_MAX_*` limits are passed in (not read from settings here) so this stays a pure,
    settings-free function to unit test."""
    nodes = list(definition.get("nodes", []))
    edges = list(definition.get("edges", []))

    incoming = {node["id"]: 0 for node in nodes}
    for edge in edges:
        if edge["to"] in incoming:
            incoming[edge["to"]] += 1
    starts = [node_id for node_id, count in incoming.items() if count == 0]
    if len(starts) != 1:
        raise ApiError(409, "conflict", "workflow has no single start node to practice")
    start_node_id = starts[0]

    prepare_config: dict[str, Any] = {
        "sql_statements": _collect_sql_statements(definition),
        "max_tables": max_tables,
        "max_rows_per_table": max_rows_per_table,
        "max_rows_total": max_rows_total,
        "large_table_policy": body.large_table_policy,
        "llm_mode": body.llm,
    }
    if body.limit_items is not None:
        prepare_config["limit_items"] = body.limit_items

    prepare_node = {
        "id": "practice_prepare",
        "type": "_practice_prepare",
        "version": 1,
        "config": prepare_config,
    }
    spliced = dict(definition)
    spliced["nodes"] = [prepare_node, *nodes]
    spliced["edges"] = [{"from": "practice_prepare", "to": start_node_id}, *edges]
    return spliced


@router.post(
    "/v1/agents/{agent_id}/practice", response_model=PracticeRunStartedOut, status_code=202
)
async def practice_agent_route(
    agent_id: str, body: PracticeRunRequest, session: SessionDep
) -> PracticeRunStartedOut:
    agent = await _get_agent_or_404(session, agent_id)
    workflow = await _latest_draft(session, agent_id)
    if workflow is None:
        workflow = await _get_current_workflow(session, agent)
    if workflow is None:
        raise ApiError(409, "conflict", "agent has no workflow version to practice")

    settings = get_settings()
    definition = splice_practice_prepare(
        workflow.definition,
        body=body,
        max_tables=settings.practice_max_tables,
        max_rows_per_table=settings.practice_max_rows_per_table,
        max_rows_total=settings.practice_max_rows_total,
    )
    run = await start_run(
        session,
        kind="agent",
        agent_id=agent.id,
        workflow_id=workflow.id,
        definition=definition,
        mode="practice",
        trigger="manual",
        input=body.input,
    )
    await record_audit(
        session,
        actor=DEFAULT_ACTOR,
        action="agent.practice",
        subject_type="agent",
        subject_id=agent_id,
        details={"run_id": run.id, "workflow_id": workflow.id},
    )
    return PracticeRunStartedOut(run_id=run.id)


@router.get("/v1/runs/{run_id}/practice-report", response_model=PracticeReportOut)
async def get_practice_report_route(run_id: str, session: SessionDep) -> PracticeReportOut:
    run = await session.get(Run, run_id)
    if run is None:
        raise ApiError(404, "not_found", f"run {run_id!r} not found")
    report = (
        (await session.execute(select(PracticeReport).where(PracticeReport.run_id == run_id)))
        .scalars()
        .first()
    )
    if report is None:
        raise ApiError(404, "not_found", f"no practice report for run {run_id!r} yet")
    return PracticeReportOut(run_id=run_id, report=report.report)


__all__ = ["router", "splice_practice_prepare"]
