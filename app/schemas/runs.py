from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.domain.runs.status import ExecutionStatus

OptionalText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class PipelineRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config_version_id: UUID | None = None
    source_commit: OptionalText | None = None
    source_branch: OptionalText | None = None
    repository_id: UUID | None = None
    trigger_type: OptionalText | None = None
    triggered_by: OptionalText | None = None


class LocalPipelineRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: UUID
    branch: OptionalText
    mode: Literal["validation_only", "full_ci", "full_cicd"] = "validation_only"


class PipelineRunEligibilityResponse(BaseModel):
    mode: Literal["validation_only", "full_ci", "full_cicd"]
    eligible: bool
    required_capabilities: list[str]
    available_capabilities: list[str]
    blockers: list[str]
    component_id: UUID | None = None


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


class StepLogEntryResponse(BaseModel):
    stream: Literal["stdout", "stderr"]
    level: Literal["DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "FATAL"]
    message: str


class StepRunResponse(BaseModel):
    id: UUID
    stage_run_id: UUID
    step_definition_id: str
    name: str
    order: int
    depends_on: list[str]
    continue_on_error: bool = False
    status: ExecutionStatus
    command: list[str] | None
    image: str | None = None
    working_directory: str | None
    timeout_seconds: int | None
    started_at: datetime | None
    finished_at: datetime | None
    duration_seconds: float | None
    exit_code: int | None
    stdout: str
    stderr: str
    log_entries: list[StepLogEntryResponse] = Field(default_factory=list)
    logs_truncated: bool = False


class RunLogRecordResponse(BaseModel):
    id: UUID
    pipeline_run_id: UUID
    step_run_id: UUID
    sequence: int
    run_sequence: int
    stream: Literal["stdout", "stderr"]
    level: Literal["DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "FATAL"]
    content: str
    message: str
    created_at: datetime


class RunLogPageResponse(BaseModel):
    entries: list[RunLogRecordResponse]
    next_sequence: int
    has_more: bool


class StageRunSummaryResponse(BaseModel):
    id: UUID
    pipeline_run_id: UUID
    stage_definition_id: str
    name: str
    order: int
    depends_on: list[str]
    status: ExecutionStatus
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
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
    repository_id: UUID | None
    trigger_type: str | None
    run_mode: Literal["validation_only", "full_ci", "full_cicd"] | None = None
    triggered_by: str | None
    commit_author: str | None = None
    commit_message: str | None = None
    commit_timestamp: datetime | None = None
    pull_request_number: int | None = None
    runtime_outputs: dict[str, str] = Field(default_factory=dict)
    status: ExecutionStatus
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    created_at: datetime
    counters: RunCountersResponse


class PipelineRunDetailResponse(PipelineRunSummaryResponse):
    stages: list[StageRunDetailResponse]
