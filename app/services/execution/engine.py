from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from app.core.exceptions import (
    EntityNotFoundError,
    UnsupportedOperationError,
)
from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId
from app.domain.pipelines.definitions import (
    ControlledCommand,
    StepDefinition,
)
from app.domain.runs.models import PipelineRun, StageRun
from app.domain.runs.orchestration import (
    record_step_failed,
    record_step_passed,
)
from app.domain.runs.state_machine import transition
from app.domain.runs.status import (
    SUCCESSFUL_TERMINAL_STATUSES,
    ExecutionStatus,
)
from app.services.ports import (
    CommandExecutorPort,
    PipelineRunRepositoryPort,
    RunWorkspacePort,
)


@dataclass(frozen=True, slots=True)
class CommandExecutionResult:
    stdout: str
    stderr: str
    exit_code: int | None
    started_at: datetime
    finished_at: datetime
    timed_out: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.timed_out and self.exit_code == 0

    @property
    def duration_seconds(self) -> float:
        return (self.finished_at - self.started_at).total_seconds()


# Executes only the dependencies and operations present in resolved topology.
# It contains no catalog of recognized stage or step names.
class PipelineExecutionEngine:
    """Execute an immutable resolved definition without stage-name assumptions."""

    def __init__(
        self, executor: CommandExecutorPort, workspaces: RunWorkspacePort
    ) -> None:
        self._executor = executor
        self._workspaces = workspaces

    async def execute(
        self,
        run: PipelineRun,
        checkpoint: Callable[[PipelineRun], None] | None = None,
    ) -> PipelineRun:
        self._validate_supported_operations(run)
        workspace = self._workspaces.prepare(run.id)
        run = transition(run, ExecutionStatus.QUEUED)
        run = transition(run, ExecutionStatus.RUNNING)
        self._checkpoint(run, checkpoint)

        remaining = {stage.stage_id for stage in run.resolved_definition.stages}
        while remaining:
            # Resolve dependency-ready stages from the user-defined DAG.
            # Stage names are never interpreted by the execution engine.
            ready = [
                stage
                for stage in run.resolved_definition.stages
                if stage.stage_id in remaining
                and all(
                    run.stage(dependency).status in SUCCESSFUL_TERMINAL_STATUSES
                    for dependency in stage.depends_on
                )
            ]
            if not ready:
                raise DomainValidationError(
                    "pipeline execution has no dependency-ready stage"
                )
            stage_definition = min(ready, key=lambda item: item.order)
            run = await self._execute_stage(
                run, stage_definition.stage_id, workspace, checkpoint
            )
            remaining.remove(stage_definition.stage_id)
            if run.status is ExecutionStatus.FAILED:
                return run
        return run

    async def _execute_stage(
        self,
        run: PipelineRun,
        stage_definition_id: str,
        workspace: Path,
        checkpoint: Callable[[PipelineRun], None] | None,
    ) -> PipelineRun:
        stage = transition(run.stage(stage_definition_id), ExecutionStatus.QUEUED)
        stage = transition(stage, ExecutionStatus.RUNNING)
        run = run.replace_stage(stage)
        self._checkpoint(run, checkpoint)
        definition = run.resolved_definition.stage(stage_definition_id)
        remaining = {step.step_id for step in definition.steps}

        while remaining:
            # Step execution follows only depends_on relationships and order;
            # arbitrary step IDs and names remain presentation data.
            stage = run.stage(stage_definition_id)
            ready = [
                step
                for step in definition.steps
                if step.step_id in remaining
                and all(
                    self._step_status(stage, dependency) in SUCCESSFUL_TERMINAL_STATUSES
                    for dependency in step.depends_on
                )
            ]
            if not ready:
                raise DomainValidationError(
                    f"stage {stage_definition_id} has no dependency-ready step"
                )
            step_definition = min(ready, key=lambda item: item.order)
            run = await self._execute_step(
                run, stage_definition_id, step_definition, workspace, checkpoint
            )
            remaining.remove(step_definition.step_id)
            if run.status is ExecutionStatus.FAILED:
                return run
        return run

    async def _execute_step(
        self,
        run: PipelineRun,
        stage_definition_id: str,
        definition: StepDefinition,
        workspace: Path,
        checkpoint: Callable[[PipelineRun], None] | None,
    ) -> PipelineRun:
        stage = run.stage(stage_definition_id)
        step = next(
            item
            for item in stage.steps
            if item.step_definition_id == definition.step_id
        )
        step = transition(step, ExecutionStatus.QUEUED)
        step = transition(step, ExecutionStatus.RUNNING)
        run = run.replace_stage(stage.replace_step(step))
        self._checkpoint(run, checkpoint)

        operation = definition.operation
        if not isinstance(operation, ControlledCommand):
            raise UnsupportedOperationError(
                f"built-in action execution is not available: {definition.step_id}"
            )
        result = await self._executor.execute(operation, workspace)
        stage = run.stage(stage_definition_id)
        step = next(
            item
            for item in stage.steps
            if item.step_definition_id == definition.step_id
        )
        step = replace(
            step,
            started_at=result.started_at,
            finished_at=result.finished_at,
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
        )
        run = run.replace_stage(stage.replace_step(step))
        if result.succeeded:
            run = record_step_passed(run, stage_definition_id, definition.step_id)
        else:
            run = record_step_failed(run, stage_definition_id, definition.step_id)
        self._checkpoint(run, checkpoint)
        return run

    @staticmethod
    def _checkpoint(
        run: PipelineRun,
        checkpoint: Callable[[PipelineRun], None] | None,
    ) -> None:
        if checkpoint is not None:
            checkpoint(run)

    @staticmethod
    def _step_status(stage: StageRun, step_definition_id: str) -> ExecutionStatus:
        return next(
            step.status
            for step in stage.steps
            if step.step_definition_id == step_definition_id
        )

    @staticmethod
    def _validate_supported_operations(run: PipelineRun) -> None:
        for stage in run.resolved_definition.stages:
            for step in stage.steps:
                if not isinstance(step.operation, ControlledCommand):
                    raise UnsupportedOperationError(
                        "Pipeline Execution MVP supports ControlledCommand only; "
                        f"step {step.step_id} uses a built-in action"
                    )


# Coordinates repository checkpoints around the engine so API reads can
# observe RUNNING and terminal immutable snapshots.
class PipelineExecutionService:
    def __init__(
        self, runs: PipelineRunRepositoryPort, engine: PipelineExecutionEngine
    ) -> None:
        self._runs = runs
        self._engine = engine

    async def execute(self, run_id: EntityId) -> PipelineRun:
        run = self._runs.get(run_id)
        if run is None:
            raise EntityNotFoundError("pipeline run", run_id)
        executed = await self._engine.execute(run, self._runs.replace)
        self._runs.replace(executed)
        return executed
