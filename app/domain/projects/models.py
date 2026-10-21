from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.common.validation import require_text


class ProjectStatus(StrEnum):
    NOT_CONFIGURED = "not_configured"
    SUCCESS = "success"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class Project:
    name: str
    description: str = ""
    status: ProjectStatus = ProjectStatus.NOT_CONFIGURED
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)
    organization_id: UUID | None = None

    def __post_init__(self) -> None:
        require_text(self.name, "project name")
