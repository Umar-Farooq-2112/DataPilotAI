"""Projects API: lists the tenant's projects, so the connection-create form can offer a dropdown
instead of asking for an opaque `prj_` id with no way to discover one (the connection form's
`project_id` is a real FK, RESTRICT-enforced per SPEC-002, but there was no endpoint to read it
from until now). No create/update/delete yet - projects are still seeded, not self-service."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import require_admin, tenant_db_session
from core.common.models import Project
from core.common.tenancy import tenant_select

router = APIRouter(prefix="/v1/projects", tags=["projects"], dependencies=[Depends(require_admin)])

SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]


class ProjectOut(BaseModel):
    id: str
    name: str

    @classmethod
    def from_model(cls, project: Project) -> "ProjectOut":
        return cls(id=project.id, name=project.name)


@router.get("", response_model=list[ProjectOut])
async def list_projects_route(session: SessionDep) -> list[ProjectOut]:
    result = await session.execute(tenant_select(Project).order_by(Project.name))
    return [ProjectOut.from_model(row) for row in result.scalars().all()]
