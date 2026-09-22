from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.common.validation import require_text


class PipelineDefinitionMode(StrEnum):
    STANDARD_TEMPLATE = "STANDARD_TEMPLATE"
    ADVANCED_DEVOPS_YAML = "ADVANCED_DEVOPS_YAML"


@dataclass(frozen=True, slots=True)
class Pipeline:
    repository_id: EntityId
    name: str
    description: str = ""
    current_config_version_id: EntityId | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        require_text(self.name, "pipeline name")


@dataclass(frozen=True, slots=True)
class PipelineConfigVersion:
    pipeline_id: EntityId
    version: int
    definition_mode: PipelineDefinitionMode
    canonical_definition: str
    content_hash: str
    schema_version: str = "1"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        if self.version < 1:
            raise DomainValidationError("pipeline config version must be at least 1")
        require_text(self.canonical_definition, "canonical definition")
        require_text(self.content_hash, "pipeline config content_hash")
        require_text(self.schema_version, "pipeline config schema_version")
