from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.domain.runs.status import ExecutionStatus

OptionalText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class PipelineRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config_version_id: UUID | None = None
    source_commit: OptionalText | None = None
    source_branch: OptionalText | None = None
    trigger_type: OptionalText | None = None
    triggered_by: OptionalText | None = None


class RunCountersResponse(BaseModel):
    total_stages: int
    completed_stages: int
    failed_stages: int
    blocked_stages: int
    running_stages: int
    total_steps: int
    completed_steps: int
    failed_steps: int
    blocked_steps: int
    running_steps: int


class StageCountersResponse(BaseModel):
    total_steps: int
    completed_steps: int
    failed_steps: int
    blocked_steps: int
    running_steps: int


class StepRunResponse(BaseModel):
    id: UUID
    stage_run_id: UUID
    step_definition_id: str
    name: str
    order: int
    depends_on: list[str]
    status: ExecutionStatus
    command: list[str] | None
    working_directory: str | None
    timeout_seconds: int | None
    started_at: datetime | None
    finished_at: datetime | None
    duration_seconds: float | None
    exit_code: int | None
    stdout: str
    stderr: str


class StageRunSummaryResponse(BaseModel):
    id: UUID
    pipeline_run_id: UUID
    stage_definition_id: str
    name: str
    order: int
    depends_on: list[str]
    status: ExecutionStatus
    counters: StageCountersResponse


class StageRunDetailResponse(StageRunSummaryResponse):
    steps: list[StepRunResponse]


class PipelineRunSummaryResponse(BaseModel):
    id: UUID
    pipeline_id: UUID
    config_version_id: UUID
    resolved_definition_id: UUID
    source_commit: str | None
    source_branch: str | None
    trigger_type: str | None
    triggered_by: str | None
    status: ExecutionStatus
    created_at: datetime
    counters: RunCountersResponse


class PipelineRunDetailResponse(PipelineRunSummaryResponse):
    stages: list[StageRunDetailResponse]
