import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from app.core.exceptions import (
    EntityNotFoundError,
    UnsupportedOperationError,
)
from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ContainerCommand,
    ControlledCommand,
    StageDefinition,
    StepDefinition,
)
from app.domain.runs.models import PipelineRun, StageRun
from app.domain.runs.orchestration import (
    record_step_failed,
    record_step_passed,
    record_step_skipped,
)
from app.domain.runs.state_machine import transition
from app.domain.runs.status import (
    SUCCESSFUL_TERMINAL_STATUSES,
    ExecutionStatus,
)
from app.services.execution.actions import ActionRegistry
from app.services.execution.results import (
    CommandExecutionResult as CommandExecutionResult,
)
from app.services.ports import (
    CommandExecutorPort,
    PipelineRunRepositoryPort,
    RunWorkspacePort,
)


# Executes only the dependencies and operations present in resolved topology.
# It contains no catalog of recognized stage or step names.
class PipelineExecutionEngine:
    """Execute an immutable resolved definition without stage-name assumptions."""

    def __init__(
        self,
        executor: CommandExecutorPort,
        workspaces: RunWorkspacePort,
        actions: ActionRegistry | None = None,
    ) -> None:
        self._executor = executor
        self._workspaces = workspaces
        self._actions = actions or ActionRegistry()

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

        if run.resolved_definition.groups:
            return await self._execute_groups(run, workspace, checkpoint)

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

    async def _execute_groups(
        self,
        run: PipelineRun,
        workspace: Path,
        checkpoint: Callable[[PipelineRun], None] | None,
    ) -> PipelineRun:
        remaining = {group.group_id for group in run.resolved_definition.groups}
        passed: set[str] = set()
        while remaining:
            ready = [
                group
                for group in run.resolved_definition.groups
                if group.group_id in remaining
                and all(dependency in passed for dependency in group.depends_on)
            ]
            if not ready:
                raise DomainValidationError(
                    "pipeline execution has no dependency-ready group"
                )
            group = min(ready, key=lambda item: item.order)
            stage_remaining = {stage.stage_id for stage in group.stages}
            while stage_remaining:
                stage_ready = [
                    stage
                    for stage in group.stages
                    if stage.stage_id in stage_remaining
                    and all(
                        run.stage(dependency).status
                        in SUCCESSFUL_TERMINAL_STATUSES
                        for dependency in stage.depends_on
                    )
                ]
                if not stage_ready:
                    raise DomainValidationError(
                        f"group {group.group_id} has no dependency-ready stage"
                    )
                stage = min(stage_ready, key=lambda item: item.order)
                run = await self._execute_stage(
                    run, stage.stage_id, workspace, checkpoint
                )
                stage_remaining.remove(stage.stage_id)
                if run.status is ExecutionStatus.FAILED:
                    run = self._block_pending(run)
                    self._checkpoint(run, checkpoint)
                    return run
            passed.add(group.group_id)
            remaining.remove(group.group_id)
        return run

    @staticmethod
    def _block_pending(run: PipelineRun) -> PipelineRun:
        for stage in run.stages:
            if stage.status is not ExecutionStatus.PENDING:
                continue
            blocked_steps = tuple(
                transition(step, ExecutionStatus.BLOCKED)
                if step.status is ExecutionStatus.PENDING
                else step
                for step in stage.steps
            )
            run = run.replace_stage(
                transition(replace(stage, steps=blocked_steps), ExecutionStatus.BLOCKED)
            )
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
                    self._step_dependency_succeeded(
                        stage, definition, dependency
                    )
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
        finalized = self._finalize_tolerated_stage(run, stage_definition_id)
        if finalized != run:
            self._checkpoint(finalized, checkpoint)
        return finalized

    async def _execute_step(
        self,
        run: PipelineRun,
        stage_definition_id: str,
        definition: StepDefinition,
        workspace: Path,
        checkpoint: Callable[[PipelineRun], None] | None,
    ) -> PipelineRun:
        stage = run.stage(stage_definition_id)
        if not self._condition_matches(definition, workspace):
            run = record_step_skipped(
                run, stage_definition_id, definition.step_id
            )
            self._checkpoint(run, checkpoint)
            return run
        step = next(
            item
            for item in stage.steps
            if item.step_definition_id == definition.step_id
        )
        step = transition(step, ExecutionStatus.QUEUED)
        step = transition(step, ExecutionStatus.RUNNING)
        run = run.replace_stage(stage.replace_step(step))
        self._checkpoint(run, checkpoint)

        operation = self._resolve_operation(definition.operation, run)
        if isinstance(operation, BuiltInActionReference):
            result = await self._actions.lookup(operation.reference).execute(
                operation, run, workspace
            )
        else:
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
        if result.outputs:
            run = run.with_outputs(result.outputs)
        if result.succeeded:
            run = record_step_passed(run, stage_definition_id, definition.step_id)
        else:
            run = record_step_failed(
                run,
                stage_definition_id,
                definition.step_id,
                continue_on_error=definition.continue_on_error,
            )
            if definition.continue_on_error:
                stage = run.stage(stage_definition_id)
                step = next(
                    item
                    for item in stage.steps
                    if item.step_definition_id == definition.step_id
                )
                step = replace(step, finished_at=result.finished_at)
                run = run.replace_stage(stage.replace_step(step))
        self._checkpoint(run, checkpoint)
        return run

    @staticmethod
    def _condition_matches(definition: StepDefinition, workspace: Path) -> bool:
        required = all(
            (workspace / path).is_file() for path in definition.if_files_all
        )
        absent = all(
            not (workspace / path).exists() for path in definition.if_files_none
        )
        return required and absent

    @classmethod
    def _resolve_operation(cls, operation, run: PipelineRun):
        if isinstance(operation, ContainerCommand):
            return replace(
                operation,
                image=cls._resolve_text(operation.image, run),
                argv=tuple(cls._resolve_text(value, run) for value in operation.argv),
            )
        if isinstance(operation, BuiltInActionReference):
            return replace(
                operation,
                inputs=tuple(
                    (
                        key,
                        cls._resolve_text(value, run)
                        if isinstance(value, str)
                        else value,
                    )
                    for key, value in operation.inputs
                ),
            )
        return operation

    @staticmethod
    def _resolve_text(value: str, run: PipelineRun) -> str:
        run_values = {
            "id": str(run.id),
            "pipeline_id": str(run.pipeline_id),
            "repository": str(run.repository_id or ""),
            "branch": run.source_branch or "",
            "commit_sha": run.source_commit or "",
            "trigger_type": run.trigger_type or "",
            "triggered_by": run.triggered_by or "",
            "commit_author": run.commit_author or "",
            "commit_message": run.commit_message or "",
            "commit_timestamp": (
                run.commit_timestamp.isoformat() if run.commit_timestamp else ""
            ),
            "pull_request_number": (
                str(run.pull_request_number)
                if run.pull_request_number is not None
                else "N/A"
            ),
        }
        outputs = run.output_values()
        def substitute(match: re.Match[str]) -> str:
            scope, key = match.group(1), match.group(2)
            values = run_values if scope == "run" else outputs
            if key not in values:
                raise DomainValidationError(
                    f"runtime value is not available: {scope}.{key}"
                )
            return values[key]
        return re.sub(r"\$\{(run|outputs)\.([a-z][a-z0-9_]*)\}", substitute, value)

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

    @classmethod
    def _step_dependency_succeeded(
        cls,
        stage: StageRun,
        definition: StageDefinition,
        step_definition_id: str,
    ) -> bool:
        status = cls._step_status(stage, step_definition_id)
        if status in SUCCESSFUL_TERMINAL_STATUSES:
            return True
        dependency = next(
            step for step in definition.steps if step.step_id == step_definition_id
        )
        return status is ExecutionStatus.FAILED and dependency.continue_on_error

    @staticmethod
    def _finalize_tolerated_stage(
        run: PipelineRun, stage_definition_id: str
    ) -> PipelineRun:
        stage = run.stage(stage_definition_id)
        if stage.status is not ExecutionStatus.RUNNING:
            return run
        definition = run.resolved_definition.stage(stage_definition_id)
        definitions = {step.step_id: step for step in definition.steps}
        tolerated = all(
            step.status in SUCCESSFUL_TERMINAL_STATUSES
            or (
                step.status is ExecutionStatus.FAILED
                and definitions[step.step_definition_id].continue_on_error
            )
            for step in stage.steps
        )
        if not tolerated:
            return run
        run = run.replace_stage(transition(stage, ExecutionStatus.PASSED))
        if all(
            item.status in SUCCESSFUL_TERMINAL_STATUSES for item in run.stages
        ):
            run = transition(run, ExecutionStatus.PASSED)
        return run

    def _validate_supported_operations(self, run: PipelineRun) -> None:
        for stage in run.resolved_definition.stages:
            for step in stage.steps:
                if isinstance(step.operation, BuiltInActionReference):
                    if self._actions.supports(step.operation.reference):
                        continue
                    raise UnsupportedOperationError(
                        "Pipeline Execution MVP supports ControlledCommand only unless "
                        "a built-in action is registered; action is not registered: "
                        f"{step.operation.reference}"
                    )
                if not isinstance(
                    step.operation, (ControlledCommand, ContainerCommand)
                ):
                    raise UnsupportedOperationError(
                        f"step {step.step_id} uses an unsupported operation"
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

