from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.domain.repositories.models import GitProvider

CredentialName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]


class RepositoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: GitProvider
    credential_id: UUID
    repository_url: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=1024),
    ]


class RepositoryCredentialCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credential_name: CredentialName
    provider: GitProvider
    username: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]
    pat_token: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    description: Annotated[str, StringConstraints(max_length=2000)] = ""
    username_is_secret: bool = False


class RepositoryCredentialResponse(BaseModel):
    # Built from the domain object; secret fields are simply not declared.
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    pipeline_id: UUID
    provider: GitProvider
    credential_name: str
    username_is_secret: bool
    description: str
    created_at: datetime


class RepositoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    pipeline_id: UUID
    provider: GitProvider
    external_id: str
    full_name: str
    default_branch: str
    repository_url: str
    credential_id: UUID
    description: str
    created_at: datetime
