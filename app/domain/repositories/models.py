from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.common.validation import require_text


class GitProvider(StrEnum):
    GITHUB = "github"
    BITBUCKET = "bitbucket"


@dataclass(frozen=True, slots=True)
class RepositoryCredential:
    pipeline_id: UUID
    provider: GitProvider
    credential_name: str
    username_value: str
    encrypted_pat_token: str
    username_is_secret: bool
    description: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        require_text(self.credential_name, "credential name")
        require_text(self.username_value, "credential username")
        require_text(self.encrypted_pat_token, "encrypted PAT token")


@dataclass(frozen=True, slots=True)
class Repository:
    pipeline_id: UUID
    provider: GitProvider
    external_id: str
    full_name: str
    default_branch: str
    repository_url: str
    credential_id: UUID
    description: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        require_text(self.external_id, "repository external_id")
        require_text(self.full_name, "repository full_name")
        require_text(self.repository_url, "repository URL")
