from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

RequiredText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class RepositoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: RequiredText
    external_id: RequiredText
    full_name: RequiredText
    default_branch: RequiredText
    repository_url: RequiredText | None = None


class RepositorySummaryResponse(BaseModel):
    id: UUID
    pipeline_id: UUID
    provider: str
    external_id: str
    full_name: str
    default_branch: str
    repository_url: str | None
    created_at: datetime


class RepositoryDetailResponse(RepositorySummaryResponse):
    pass
