from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.domain.pipelines.models import PipelineDefinitionMode

RequiredText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class PipelineCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: RequiredText
    description: Annotated[str, StringConstraints(max_length=2000)] = ""


class PipelineRetentionPolicyResponse(BaseModel):
    enabled: bool
    keep_days: int
    keep_last_runs: int
    log_retention_days: int
    artifact_retention_days: int
    preserve_release_evidence: Literal[True] = True


class PipelineRetentionPolicyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    keep_days: int = Field(default=90, ge=1, le=3650)
    keep_last_runs: int = Field(default=100, ge=1, le=10000)
    log_retention_days: int = Field(default=30, ge=1, le=3650)
    artifact_retention_days: int = Field(default=14, ge=1, le=3650)

    @model_validator(mode="after")
    def validate_child_retention(self) -> "PipelineRetentionPolicyUpdateRequest":
        if self.log_retention_days > self.keep_days:
            raise ValueError("log_retention_days cannot exceed keep_days")
        if self.artifact_retention_days > self.keep_days:
            raise ValueError("artifact_retention_days cannot exceed keep_days")
        return self


class PipelineSummaryResponse(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    description: str
    current_config_version_id: UUID | None
    retention_policy: PipelineRetentionPolicyResponse
    created_at: datetime


class PipelineDetailResponse(PipelineSummaryResponse):
    pass


class PipelineConfigVersionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    definition_mode: PipelineDefinitionMode = PipelineDefinitionMode.STANDARD_TEMPLATE
    configuration: dict[str, Any] = Field(min_length=1)
    schema_version: RequiredText = "1"


class PipelineConfigVersionResponse(BaseModel):
    id: UUID
    pipeline_id: UUID
    version: int
    definition_mode: PipelineDefinitionMode
    configuration: dict[str, Any]
    content_hash: str
    schema_version: str
    created_at: datetime


class BuiltInActionResponse(BaseModel):
    kind: Literal["BUILT_IN_ACTION"] = "BUILT_IN_ACTION"
    action_name: str
    action_version: str
    inputs: dict[str, Any] = Field(default_factory=dict)


class ControlledCommandResponse(BaseModel):
    kind: Literal["CONTROLLED_COMMAND"] = "CONTROLLED_COMMAND"
    argv: list[str]
    working_directory: str | None
    timeout_seconds: int | None


class ContainerCommandResponse(BaseModel):
    kind: Literal["CONTAINER_COMMAND"] = "CONTAINER_COMMAND"
    image: str
    argv: list[str]
    working_directory: str | None
    timeout_seconds: int | None
    mount_docker_socket: bool = False
    shared_cache: str | None = None
    environment_names: list[str] = Field(default_factory=list)


class StepDefinitionResponse(BaseModel):
    step_id: str
    name: str
    order: int
    depends_on: list[str]
    continue_on_error: bool = False
    if_files_all: list[str] = Field(default_factory=list)
    if_files_none: list[str] = Field(default_factory=list)
    operation: (
        BuiltInActionResponse | ControlledCommandResponse | ContainerCommandResponse
    ) = Field(discriminator="kind")


class StageDefinitionResponse(BaseModel):
    stage_id: str
    name: str
    order: int
    depends_on: list[str]
    steps: list[StepDefinitionResponse]
    group_id: str = "default"


class GroupDefinitionResponse(BaseModel):
    group_id: str
    name: str
    order: int
    depends_on: list[str]
    if_files_all: list[str] = Field(default_factory=list)
    if_files_none: list[str] = Field(default_factory=list)
    stages: list[StageDefinitionResponse]


class ResolvedPipelineDefinitionResponse(BaseModel):
    id: UUID
    config_version_id: UUID
    content_hash: str
    schema_version: str
    stages: list[StageDefinitionResponse]
    groups: list[GroupDefinitionResponse] = Field(default_factory=list)
