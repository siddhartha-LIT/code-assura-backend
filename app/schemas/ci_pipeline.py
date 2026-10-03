from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.pipelines.components import (
    ArtifactType,
    ComponentFramework,
    ComponentLanguage,
    ComponentType,
    DatabaseType,
    MigrationTool,
)


class PipelineComponentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pipeline_id: UUID
    component: ComponentType
    language: ComponentLanguage
    framework: ComponentFramework
    artifact_type: ArtifactType
    database: DatabaseType
    migration_tool: MigrationTool
    # Omitted means the language's default runtime version.
    language_version: str | None = Field(
        default=None, max_length=20, pattern=r"^\d+(\.\d+){0,2}$"
    )


class PipelineComponentResponse(BaseModel):
    id: UUID
    pipeline_id: UUID
    component: ComponentType
    language: ComponentLanguage
    framework: ComponentFramework
    artifact_type: ArtifactType
    database: DatabaseType
    migration_tool: MigrationTool
    language_version: str
    created_at: datetime
