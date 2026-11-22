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
class PipelineRetentionPolicy:
    enabled: bool = False
    keep_days: int = 90
    keep_last_runs: int = 100
    log_retention_days: int = 30
    artifact_retention_days: int = 14

    def __post_init__(self) -> None:
        values = {
            "keep_days": self.keep_days,
            "keep_last_runs": self.keep_last_runs,
            "log_retention_days": self.log_retention_days,
            "artifact_retention_days": self.artifact_retention_days,
        }
        for name, value in values.items():
            if value < 1:
                raise DomainValidationError(f"{name} must be at least 1")
        if self.log_retention_days > self.keep_days:
            raise DomainValidationError("log retention cannot exceed run retention")
        if self.artifact_retention_days > self.keep_days:
            raise DomainValidationError(
                "artifact retention cannot exceed run retention"
            )


@dataclass(frozen=True, slots=True)
class Pipeline:
    project_id: EntityId
    name: str
    description: str = ""
    current_config_version_id: EntityId | None = None
    retention_policy: PipelineRetentionPolicy = field(
        default_factory=PipelineRetentionPolicy
    )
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
