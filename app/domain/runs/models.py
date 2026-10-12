from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.common.validation import require_text, require_unique
from app.domain.pipelines.definitions import ResolvedPipelineDefinition
from app.domain.pipelines.models import PipelineConfigVersion
from app.domain.runs.status import TERMINAL_STATUSES, ExecutionStatus

MAX_STEP_LOG_CONTENT_LENGTH = 65_536


@dataclass(frozen=True, slots=True)
class PendingStepLogEntry:
    step_run_id: EntityId
    stream: str
    content: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        if self.stream not in {"stdout", "stderr"}:
            raise DomainValidationError(f"unknown step log stream: {self.stream}")
        if not self.content:
            raise DomainValidationError("step log content must not be empty")
        if len(self.content) > MAX_STEP_LOG_CONTENT_LENGTH:
            raise DomainValidationError(
                "step log content exceeds the maximum entry length"
            )


@dataclass(frozen=True, slots=True)
class StepLogEntry:
    pipeline_run_id: EntityId
    step_run_id: EntityId
    sequence: int
    run_sequence: int
    stream: str
    content: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        if self.sequence < 1:
            raise DomainValidationError("step log sequence must be positive")
        if self.run_sequence < 1:
            raise DomainValidationError("run log sequence must be positive")
        if self.stream not in {"stdout", "stderr"}:
            raise DomainValidationError(f"unknown step log stream: {self.stream}")
        if not self.content:
            raise DomainValidationError("step log content must not be empty")
        if len(self.content) > MAX_STEP_LOG_CONTENT_LENGTH:
            raise DomainValidationError(
                "step log content exceeds the maximum entry length"
            )


@dataclass(frozen=True, slots=True)
class StepRun:
    stage_run_id: EntityId
    step_definition_id: str
    status: ExecutionStatus = ExecutionStatus.PENDING
    started_at: datetime | None = None
    finished_at: datetime | None = None
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    legacy_stdout: str = ""
    legacy_stderr: str = ""
    log_entries: tuple[StepLogEntry, ...] = ()
    logs_truncated: bool = False
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        require_text(self.step_definition_id, "step run definition id")
        previous_sequence = 0
        for entry in self.log_entries:
            if entry.step_run_id != self.id:
                raise DomainValidationError(
                    "step log entry must reference its containing step run"
                )
            if entry.sequence <= previous_sequence:
                raise DomainValidationError(
                    "step log entry sequences must be strictly increasing"
                )
            previous_sequence = entry.sequence
        if (
            self.started_at is not None
            and self.finished_at is not None
            and self.finished_at < self.started_at
        ):
            raise DomainValidationError(
                "step run finished_at must not be before started_at"
            )

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()


@dataclass(frozen=True, slots=True)
class StageRun:
    pipeline_run_id: EntityId
    stage_definition_id: str
    steps: tuple[StepRun, ...]
    status: ExecutionStatus = ExecutionStatus.PENDING
    started_at: datetime | None = None
    finished_at: datetime | None = None
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        require_text(self.stage_definition_id, "stage run definition id")
        if not self.steps:
            raise DomainValidationError("stage run must contain at least one step run")
        require_unique((step.id for step in self.steps), "step run ids")
        require_unique(
            (step.step_definition_id for step in self.steps),
            "step run definition ids",
        )
        for step in self.steps:
            if step.stage_run_id != self.id:
                raise DomainValidationError(
                    "step run must reference its containing stage run"
                )

    def replace_step(self, updated_step: StepRun) -> "StageRun":
        if updated_step.stage_run_id != self.id:
            raise DomainValidationError("updated step belongs to another stage run")
        found = False
        updated_steps: list[StepRun] = []
        for step in self.steps:
            if step.id == updated_step.id:
                updated_steps.append(updated_step)
                found = True
            else:
                updated_steps.append(step)
        if not found:
            raise DomainValidationError(f"unknown step run: {updated_step.id}")
        return replace(self, steps=tuple(updated_steps))

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()


@dataclass(frozen=True, slots=True)
class PipelineRun:
    pipeline_id: EntityId
    config_version: PipelineConfigVersion
    resolved_definition: ResolvedPipelineDefinition
    stages: tuple[StageRun, ...]
    source_commit: str | None = None
    source_branch: str | None = None
    repository_id: EntityId | None = None
    trigger_type: str | None = None
    triggered_by: str | None = None
    commit_author: str | None = None
    commit_message: str | None = None
    commit_timestamp: datetime | None = None
    pull_request_number: int | None = None
    runtime_outputs: tuple[tuple[str, str], ...] = ()
    status: ExecutionStatus = ExecutionStatus.PENDING
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        if self.config_version.pipeline_id != self.pipeline_id:
            raise DomainValidationError(
                "pipeline run configuration belongs to another pipeline"
            )
        if self.resolved_definition.config_version_id != self.config_version.id:
            raise DomainValidationError(
                "resolved definition must reference the run configuration version"
            )
        if self.source_commit is not None:
            require_text(self.source_commit, "pipeline run source_commit")
        if self.source_branch is not None:
            require_text(self.source_branch, "pipeline run source_branch")
        if self.trigger_type is not None:
            require_text(self.trigger_type, "pipeline run trigger_type")
        if self.triggered_by is not None:
            require_text(self.triggered_by, "pipeline run triggered_by")
        require_unique((item[0] for item in self.runtime_outputs), "run output names")
        require_unique((stage.id for stage in self.stages), "stage run ids")
        require_unique(
            (stage.stage_definition_id for stage in self.stages),
            "stage run definition ids",
        )
        expected_stage_ids = {
            stage.stage_id for stage in self.resolved_definition.stages
        }
        actual_stage_ids = {stage.stage_definition_id for stage in self.stages}
        if actual_stage_ids != expected_stage_ids:
            raise DomainValidationError(
                "pipeline run stages must exactly match the resolved definition"
            )
        for stage_run in self.stages:
            if stage_run.pipeline_run_id != self.id:
                raise DomainValidationError(
                    "stage run must reference its containing pipeline run"
                )
            stage_definition = self.resolved_definition.stage(
                stage_run.stage_definition_id
            )
            expected_step_ids = {step.step_id for step in stage_definition.steps}
            actual_step_ids = {step.step_definition_id for step in stage_run.steps}
            if actual_step_ids != expected_step_ids:
                raise DomainValidationError(
                    f"stage run {stage_run.stage_definition_id} steps must exactly "
                    "match the resolved definition"
                )

    @property
    def total_steps(self) -> int:
        return sum(len(stage.steps) for stage in self.stages)

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at is None:
            return None
        end = self.finished_at or datetime.now(UTC)
        return (end - self.started_at).total_seconds()

    @property
    def terminal_steps(self) -> int:
        return sum(
            step.status in TERMINAL_STATUSES
            for stage in self.stages
            for step in stage.steps
        )

    @property
    def passed_steps(self) -> int:
        return sum(
            step.status is ExecutionStatus.PASSED
            for stage in self.stages
            for step in stage.steps
        )

    @property
    def failed_steps(self) -> int:
        return sum(
            step.status is ExecutionStatus.FAILED
            for stage in self.stages
            for step in stage.steps
        )

    def stage(self, stage_definition_id: str) -> StageRun:
        for stage in self.stages:
            if stage.stage_definition_id == stage_definition_id:
                return stage
        raise DomainValidationError(f"unknown stage run: {stage_definition_id}")

    def replace_stage(self, updated_stage: StageRun) -> "PipelineRun":
        if updated_stage.pipeline_run_id != self.id:
            raise DomainValidationError("updated stage belongs to another pipeline run")
        found = False
        updated_stages: list[StageRun] = []
        for stage in self.stages:
            if stage.id == updated_stage.id:
                updated_stages.append(updated_stage)
                found = True
            else:
                updated_stages.append(stage)
        if not found:
            raise DomainValidationError(f"unknown stage run: {updated_stage.id}")
        return replace(self, stages=tuple(updated_stages))

    def output_values(self) -> dict[str, str]:
        return dict(self.runtime_outputs)

    def with_outputs(self, values: tuple[tuple[str, str], ...]) -> "PipelineRun":
        merged = self.output_values()
        merged.update(values)
        return replace(self, runtime_outputs=tuple(sorted(merged.items())))
