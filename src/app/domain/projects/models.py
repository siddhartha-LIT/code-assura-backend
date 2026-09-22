from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.common.validation import require_text


@dataclass(frozen=True, slots=True)
class Project:
    name: str
    description: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        require_text(self.name, "project name")
