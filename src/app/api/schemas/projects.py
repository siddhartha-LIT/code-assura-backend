from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.api.schemas.pipelines import PipelineSummaryResponse
from app.domain.projects.models import ProjectStatus

ProjectName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


class ProjectCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProjectName
    description: Annotated[str, StringConstraints(max_length=2000)] = ""


class ProjectSummaryResponse(BaseModel):
    id: UUID
    name: str
    description: str
    status: ProjectStatus
    created_at: datetime
    pipelines: list[PipelineSummaryResponse] = []


class ProjectDetailResponse(ProjectSummaryResponse):
    pass
