from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.common.validation import require_text


class GitProvider(StrEnum):
    GITHUB = "github"
    BITBUCKET = "bitbucket"


@dataclass(frozen=True, slots=True)
class RepositoryCredential:
    pipeline_id: EntityId
    provider: GitProvider
    credential_name: str
    username_value: str
    encrypted_pat_token: str
    username_is_secret: bool
    description: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        require_text(self.credential_name, "credential name")
        require_text(self.username_value, "credential username")
        require_text(self.encrypted_pat_token, "encrypted PAT token")


@dataclass(frozen=True, slots=True)
class Repository:
    pipeline_id: EntityId
    provider: str
    external_id: str
    full_name: str
    default_branch: str
    repository_url: str | None = None
    credential_id: EntityId | None = None
    description: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        require_text(self.provider, "repository provider")
        require_text(self.external_id, "repository external_id")
        require_text(self.full_name, "repository full_name")
        require_text(self.default_branch, "repository default_branch")
        if self.repository_url is not None:
            require_text(self.repository_url, "repository URL")
