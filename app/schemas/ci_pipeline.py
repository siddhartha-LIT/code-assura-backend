from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.domain.pipelines.components import (
    ArtifactType,
    ComponentFramework,
    ComponentLanguage,
    ComponentType,
    DatabaseType,
    MigrationTool,
)
from app.domain.pipelines.paths import validate_dockerfile_directory
from app.domain.pipelines.triggers import TriggerType, WebhookContentType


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
    dockerfile_directory: str = Field(default=".", max_length=512)

    @field_validator("dockerfile_directory")
    @classmethod
    def valid_dockerfile_directory(cls, value: str) -> str:
        return validate_dockerfile_directory(value)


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
    dockerfile_directory: str
    created_at: datetime


class PipelineTriggerCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pipeline_id: UUID
    repository_id: UUID
    trigger_type: TriggerType
    branch: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
    ]
    webhook_name: Annotated[str, StringConstraints(max_length=255)] = ""
    webhook_url: Annotated[str, StringConstraints(max_length=1024)] = ""
    secret_token: Annotated[str | None, StringConstraints(max_length=4096)] = None
    content_type: WebhookContentType = WebhookContentType.JSON
    enabled: bool = True


class PipelineTriggerResponse(BaseModel):
    id: UUID
    pipeline_id: UUID
    repository_id: UUID
    trigger_type: TriggerType
    branch: str
    webhook_name: str
    webhook_url: str
    secret_configured: bool
    content_type: str
    enabled: bool
    created_at: datetime


class PipelineTriggerValidationResponse(BaseModel):
    repository_access_validated: bool
    branch_exists: bool
    webhook_url_format_validated: bool | None


class PipelineTriggerCreateResponse(PipelineTriggerResponse):
    validation: PipelineTriggerValidationResponse
