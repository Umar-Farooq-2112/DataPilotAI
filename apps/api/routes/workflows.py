"""Workflow catalog and validation routes (R10): `GET /v1/nodes`, `POST /v1/workflows/validate`."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from apps.api.deps import require_admin, require_not_mcp_only_mode
from core.blocks.base import NodeCategory, NodeKind, SideEffect
from core.blocks.registry import list_nodes
from core.workflows.lint import lint_workflow
from core.workflows.validate import validate

router = APIRouter(
    dependencies=[Depends(require_admin), Depends(require_not_mcp_only_mode)]
)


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
    # SPEC-007 R14: internal nodes (platform-built workflows only) are excluded here.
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
        if not spec.internal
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
    warnings = [IssueModel(path=i.path, code=i.code, message=i.message) for i in report.warnings]
    if report.valid:
        # SPEC-011 R7.4/R9: lint only runs on a structurally valid workflow; it is its own
        # pass (not part of `validate()` itself) since it is advisory, never blocking.
        warnings.extend(
            IssueModel(path=i.path, code=i.code, message=i.message)
            for i in lint_workflow(request.definition)
        )
    return ValidateResponse(
        valid=report.valid,
        errors=[IssueModel(path=i.path, code=i.code, message=i.message) for i in report.errors],
        warnings=warnings,
    )
