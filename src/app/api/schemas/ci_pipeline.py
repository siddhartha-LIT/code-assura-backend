from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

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


class PipelineComponentResponse(BaseModel):
    id: UUID
    pipeline_id: UUID
    component: ComponentType
    language: ComponentLanguage
    framework: ComponentFramework
    artifact_type: ArtifactType
    database: DatabaseType
    migration_tool: MigrationTool
    created_at: datetime
