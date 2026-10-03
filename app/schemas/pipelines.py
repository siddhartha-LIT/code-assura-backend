from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.domain.pipelines.models import PipelineDefinitionMode

RequiredText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class PipelineCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: RequiredText
    description: Annotated[str, StringConstraints(max_length=2000)] = ""


class PipelineSummaryResponse(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    description: str
    current_config_version_id: UUID | None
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


class ControlledCommandResponse(BaseModel):
    kind: Literal["CONTROLLED_COMMAND"] = "CONTROLLED_COMMAND"
    argv: list[str]
    working_directory: str | None
    timeout_seconds: int | None


class StepDefinitionResponse(BaseModel):
    step_id: str
    name: str
    order: int
    depends_on: list[str]
    operation: BuiltInActionResponse | ControlledCommandResponse = Field(
        discriminator="kind"
    )


class StageDefinitionResponse(BaseModel):
    stage_id: str
    name: str
    order: int
    depends_on: list[str]
    steps: list[StepDefinitionResponse]


class ResolvedPipelineDefinitionResponse(BaseModel):
    id: UUID
    config_version_id: UUID
    content_hash: str
    schema_version: str
    stages: list[StageDefinitionResponse]
