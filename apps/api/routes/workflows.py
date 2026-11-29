"""Workflow catalog and validation routes (R10): `GET /v1/nodes`, `POST /v1/workflows/validate`.

R10 says these are `require_admin` routes; that dependency belongs to SPEC-003 (web app shell /
auth), which is being built in parallel and has not merged yet. These routes are left open for now
so SPEC-006 can ship its contract; wiring `require_admin` in is a one-line addition once SPEC-003
lands (tracked, not silently dropped — see the SPEC-006 implementation note)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from core.blocks.base import NodeCategory, NodeKind, SideEffect
from core.blocks.registry import list_nodes
from core.workflows.validate import validate

router = APIRouter()


class NodeCatalogEntry(BaseModel):
    type: str
    kind: NodeKind
    version: int
    category: NodeCategory
    display_name: str
    description: str
    side_effects: SideEffect
    config_schema: dict[str, Any]
    output_schema: dict[str, Any]
    example: dict[str, Any]


@router.get("/v1/nodes", response_model=list[NodeCatalogEntry])
async def get_nodes() -> list[NodeCatalogEntry]:
    return [
        NodeCatalogEntry(
            type=spec.type,
            kind=spec.kind,
            version=spec.version,
            category=spec.category,
            display_name=spec.display_name,
            description=spec.description,
            side_effects=spec.side_effects,
            config_schema=spec.config_model.model_json_schema(),
            output_schema=spec.output_model.model_json_schema(),
            example=spec.example,
        )
        for spec in list_nodes()
    ]


class ValidateRequest(BaseModel):
    definition: dict[str, Any]


class IssueModel(BaseModel):
    path: str
    code: str
    message: str


class ValidateResponse(BaseModel):
    valid: bool
    errors: list[IssueModel]
    warnings: list[IssueModel]


@router.post(
    "/v1/workflows/validate",
    response_model=ValidateResponse,
    # Replace FastAPI's default 422 (which documents its own request-validation shape): this app's
    # `validation_exception_handler` intercepts `RequestValidationError` globally and always
    # returns 400 `validation_failed` in the envelope from docs/api/README.md instead (R10).
    responses={422: {"description": "Not used by this route; see 400 below."}},
)
async def validate_workflow(request: ValidateRequest) -> ValidateResponse:
    report = await validate(request.definition)
    return ValidateResponse(
        valid=report.valid,
        errors=[IssueModel(path=i.path, code=i.code, message=i.message) for i in report.errors],
        warnings=[IssueModel(path=i.path, code=i.code, message=i.message) for i in report.warnings],
    )
