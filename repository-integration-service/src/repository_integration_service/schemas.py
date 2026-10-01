from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from repository_integration_service.models import GitProvider

Username = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]
CredentialId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]
Description = Annotated[str, StringConstraints(max_length=2000)]
RepositoryUrl = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024)
]


class CredentialCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: CredentialId
    scope_id: UUID
    provider: GitProvider
    username: Username
    pat_token: SecretStr = Field(min_length=1, max_length=4096)
    username_is_secret: bool = False
    description: Description = ""


class CredentialResponse(BaseModel):
    id: str
    scope_id: UUID
    provider: GitProvider
    username_is_secret: bool
    description: str
    created_at: datetime


class CredentialsPage(BaseModel):
    items: list[CredentialResponse]
    offset: int
    limit: int
    total: int


class RepositoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_id: UUID
    provider: GitProvider
    credential_id: CredentialId
    repository_url: RepositoryUrl


class RepositoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    scope_id: UUID
    credential_id: str
    provider: GitProvider
    external_id: str
    full_name: str
    default_branch: str
    repository_url: str
    description: str
    created_at: datetime


class RepositoriesPage(BaseModel):
    items: list[RepositoryResponse]
    offset: int
    limit: int
    total: int
