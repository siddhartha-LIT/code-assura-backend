import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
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
from app.domain.runs.models import (
    PendingStepLogEntry,
    PipelineRun,
    StageRun,
    StepLogEntry,
)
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
from app.services.execution.diagnostic_reports import write_diagnostic_report
from app.services.execution.log_buffer import BufferedStepLogWriter
from app.services.execution.results import (
    CommandExecutionResult as CommandExecutionResult,
)
from app.services.execution.security import SecretRedactor
from app.services.execution.security_policy import apply_security_policy
from app.services.ports import (
    CommandExecutorPort,
    DeploymentTargetLockPort,
    PipelineRunRepositoryPort,
    RunWorkspacePort,
)

OutputCheckpoint = Callable[
    [EntityId, EntityId, EntityId, tuple[PendingStepLogEntry, ...]],
    tuple[StepLogEntry, ...],
]
SecurityReportSink = Callable[
    [PipelineRun, str, Path, CommandExecutionResult], None
]
logger = logging.getLogger(__name__)


# Executes only the dependencies and operations present in resolved topology.
# It contains no catalog of recognized stage or step names.
class PipelineExecutionEngine:
    """Execute an immutable resolved definition without stage-name assumptions."""

    def __init__(
        self,
        executor: CommandExecutorPort,
        workspaces: RunWorkspacePort,
        actions: ActionRegistry | None = None,
        deployment_locks: DeploymentTargetLockPort | None = None,
        log_batch_size: int = 50,
        log_flush_interval_seconds: float = 0.5,
        log_batch_max_bytes: int = 262_144,
        step_log_max_bytes: int = 10_485_760,
        log_preview_max_bytes: int = 262_144,
        security_report_sink: SecurityReportSink | None = None,
    ) -> None:
        self._executor = executor
        self._workspaces = workspaces
        self._actions = actions or ActionRegistry()
        self._deployment_locks = deployment_locks
        self._log_batch_size = log_batch_size
        self._log_flush_interval_seconds = log_flush_interval_seconds
        self._log_batch_max_bytes = log_batch_max_bytes
        self._step_log_max_bytes = step_log_max_bytes
        self._log_preview_max_bytes = log_preview_max_bytes
        self._security_report_sink = security_report_sink

    async def execute(
        self,
        run: PipelineRun,
        checkpoint: Callable[[PipelineRun], None] | None = None,
        output_checkpoint: OutputCheckpoint | None = None,
    ) -> PipelineRun:
        self._validate_supported_operations(run)
        workspace = self._workspaces.prepare(run.id)
        if run.status is ExecutionStatus.PENDING:
            run = transition(run, ExecutionStatus.QUEUED)
        elif run.status is not ExecutionStatus.QUEUED:
            raise ConflictError(f"pipeline run cannot execute from {run.status.value}")
        run = transition(run, ExecutionStatus.RUNNING)
        self._checkpoint(run, checkpoint)

        if run.resolved_definition.groups:
            return await self._execute_groups(
                run, workspace, checkpoint, output_checkpoint
            )

        remaining = {
            stage.stage_id
            for stage in run.resolved_definition.stages
            if run.stage(stage.stage_id).status not in SUCCESSFUL_TERMINAL_STATUSES
        }
        while remaining:
            # Resolve dependency-ready stages from the user-defined DAG.
            # Stage names are never interpreted by the execution engine.
            ready = [
                stage
                for stage in run.resolved_definition.stages
                if stage.stage_id in remaining
                and all(
                    self._stage_can_continue(run, dependency)
                    for dependency in stage.depends_on
                )
            ]
            if not ready:
                raise DomainValidationError(
                    "pipeline execution has no dependency-ready stage"
                )
            stage_definition = min(ready, key=lambda item: item.order)
            run = await self._execute_stage(
                run,
                stage_definition.stage_id,
                workspace,
                checkpoint,
                output_checkpoint,
            )
            remaining.remove(stage_definition.stage_id)
            if not self._stage_can_continue(run, stage_definition.stage_id):
                run = self._block_pending(run)
                self._checkpoint(run, checkpoint)
                return run
        return self._finalize_run(run)

    async def _execute_groups(
        self,
        run: PipelineRun,
        workspace: Path,
        checkpoint: Callable[[PipelineRun], None] | None,
        output_checkpoint: OutputCheckpoint | None,
    ) -> PipelineRun:
        validation_only = run.trigger_type == "MANUAL_VALIDATION"
        selected_groups = tuple(
            group
            for group in run.resolved_definition.groups
            if not validation_only
            or group.group_id.casefold() not in {"package", "dev", "dev_gate"}
        )
        if validation_only:
            for group in run.resolved_definition.groups:
                if group in selected_groups:
                    continue
                for stage in group.stages:
                    for step in stage.steps:
                        run = record_step_skipped(run, stage.stage_id, step.step_id)
            self._checkpoint(run, checkpoint)
        eligible = {
            group.group_id
            for group in selected_groups
            if all(
                run.stage(stage.stage_id).status in SUCCESSFUL_TERMINAL_STATUSES
                for stage in group.stages
            )
        }
        remaining = {
            group.group_id
            for group in selected_groups
            if group.group_id not in eligible
        }
        while remaining:
            ready = [
                group
                for group in selected_groups
                if group.group_id in remaining
                and all(dependency in eligible for dependency in group.depends_on)
            ]
            if not ready:
                raise DomainValidationError(
                    "pipeline execution has no dependency-ready group"
                )
            group = min(ready, key=lambda item: item.order)
            target = self._group_concurrency_target(group)
            if target is not None and self._deployment_locks is not None:
                async with self._deployment_locks.acquire(target):
                    run, group_completed = await self._execute_group(
                        run, group, workspace, checkpoint, output_checkpoint
                    )
            else:
                run, group_completed = await self._execute_group(
                    run, group, workspace, checkpoint, output_checkpoint
                )
            if not group_completed:
                return run
            eligible.add(group.group_id)
            remaining.remove(group.group_id)
        finalized = self._finalize_run(run)
        if finalized != run:
            self._checkpoint(finalized, checkpoint)
        return finalized

    async def _execute_group(
        self,
        run: PipelineRun,
        group,
        workspace: Path,
        checkpoint: Callable[[PipelineRun], None] | None,
        output_checkpoint: OutputCheckpoint | None,
    ) -> tuple[PipelineRun, bool]:
        stage_remaining = {
            stage.stage_id
            for stage in group.stages
            if run.stage(stage.stage_id).status not in SUCCESSFUL_TERMINAL_STATUSES
        }
        while stage_remaining:
            stage_ready = [
                stage
                for stage in group.stages
                if stage.stage_id in stage_remaining
                and all(
                    self._stage_can_continue(run, dependency)
                    for dependency in stage.depends_on
                )
            ]
            if not stage_ready:
                raise DomainValidationError(
                    f"group {group.group_id} has no dependency-ready stage"
                )
            stage = min(stage_ready, key=lambda item: item.order)
            run = await self._execute_stage(
                run,
                stage.stage_id,
                workspace,
                checkpoint,
                output_checkpoint,
            )
            stage_remaining.remove(stage.stage_id)
            if not self._stage_can_continue(run, stage.stage_id):
                run = self._block_pending(run)
                self._checkpoint(run, checkpoint)
                return run, False
        return run, True

    def _group_concurrency_target(self, group) -> str | None:
        targets = {
            target
            for stage in group.stages
            for step in stage.steps
            if isinstance(step.operation, BuiltInActionReference)
            if (target := self._actions.concurrency_target(step.operation.reference))
        }
        if len(targets) > 1:
            raise DomainValidationError(
                "one pipeline group cannot target multiple serialized deployments"
            )
        return next(iter(targets), None)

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
        output_checkpoint: OutputCheckpoint | None,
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
                    self._step_dependency_succeeded(stage, definition, dependency)
                    for dependency in step.depends_on
                )
            ]
            if not ready:
                raise DomainValidationError(
                    f"stage {stage_definition_id} has no dependency-ready step"
                )
            step_definition = min(ready, key=lambda item: item.order)
            run = await self._execute_step(
                run,
                stage_definition_id,
                step_definition,
                workspace,
                checkpoint,
                output_checkpoint,
            )
            remaining.remove(step_definition.step_id)
            if (
                self._step_status(
                    run.stage(stage_definition_id), step_definition.step_id
                )
                is ExecutionStatus.FAILED
                and not step_definition.continue_on_error
            ):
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
        output_checkpoint: OutputCheckpoint | None,
    ) -> PipelineRun:
        stage = run.stage(stage_definition_id)
        if not self._condition_matches(definition, workspace):
            run = record_step_skipped(run, stage_definition_id, definition.step_id)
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

        redactor = SecretRedactor()

        def persist_batch(
            entries: tuple[PendingStepLogEntry, ...],
        ) -> tuple[StepLogEntry, ...]:
            nonlocal run
            live_stage = run.stage(stage_definition_id)
            live_step = next(
                item
                for item in live_stage.steps
                if item.step_definition_id == definition.step_id
            )
            if output_checkpoint is not None:
                persisted = output_checkpoint(
                    run.id, live_stage.id, live_step.id, entries
                )
            else:
                step_sequence = (
                    live_step.log_entries[-1].sequence if live_step.log_entries else 0
                )
                run_sequence = max(
                    (
                        entry.run_sequence
                        for stage_item in run.stages
                        for step_item in stage_item.steps
                        for entry in step_item.log_entries
                    ),
                    default=0,
                )
                persisted = tuple(
                    StepLogEntry(
                        id=entry.id,
                        pipeline_run_id=run.id,
                        step_run_id=live_step.id,
                        sequence=step_sequence + index,
                        run_sequence=run_sequence + index,
                        stream=entry.stream,
                        content=entry.content,
                        created_at=entry.created_at,
                    )
                    for index, entry in enumerate(entries, start=1)
                )
            for entry in persisted:
                logger.info(
                    "%s",
                    entry.content.rstrip("\r\n"),
                    extra={
                        "pipeline_id": run.pipeline_id,
                        "run_id": run.id,
                        "step_id": definition.step_id,
                        "stream": entry.stream,
                    },
                )
            changes: dict[str, object] = {}
            for stream in ("stdout", "stderr"):
                value = getattr(live_step, stream)
                truncated = False
                for entry in persisted:
                    if entry.stream == stream:
                        value, item_truncated = self._append_preview(
                            value, entry.content
                        )
                        truncated = truncated or item_truncated
                changes[stream] = value
                if truncated:
                    changes["logs_truncated"] = True
            if output_checkpoint is None:
                changes["log_entries"] = live_step.log_entries + persisted
            run = run.replace_stage(
                live_stage.replace_step(replace(live_step, **changes))
            )
            if output_checkpoint is None:
                self._checkpoint(run, checkpoint)
            return persisted

        log_buffer = BufferedStepLogWriter(
            step.id,
            persist_batch,
            batch_size=self._log_batch_size,
            batch_max_bytes=self._log_batch_max_bytes,
            step_max_bytes=self._step_log_max_bytes,
            flush_interval_seconds=self._log_flush_interval_seconds,
            redactor=redactor,
        )

        def on_output(stream: str, chunk: str) -> None:
            log_buffer.append(stream, chunk)

        try:
            operation = self._resolve_operation(definition.operation, run)
        except DomainValidationError as exc:
            # Missing runtime output is a real step failure, not an engine
            # crash. The step's own continue_on_error policy still decides
            # whether dependent execution may continue.
            now = datetime.now(UTC)
            result = CommandExecutionResult(
                stdout="",
                stderr=f"{exc}\n",
                exit_code=None,
                started_at=now,
                finished_at=now,
            )
        else:
            try:
                if isinstance(operation, BuiltInActionReference):
                    result = await self._actions.lookup(operation.reference).execute(
                        operation, run, workspace, on_output
                    )
                else:
                    if isinstance(operation, ContainerCommand):
                        execute_for_run = getattr(
                            self._executor, "execute_for_run", None
                        )
                        if execute_for_run is not None:
                            result = await execute_for_run(
                                operation,
                                run,
                                workspace,
                                on_output,
                                definition.step_id,
                            )
                        else:
                            result = await self._executor.execute(
                                operation, workspace, on_output, definition.step_id
                            )
                    else:
                        result = await self._executor.execute(
                            operation, workspace, on_output
                        )
            except BaseException:
                log_buffer.close()
                raise
        result = replace(
            result,
            stdout=redactor.redact(result.stdout),
            stderr=redactor.redact(result.stderr),
        )
        write_diagnostic_report(definition.step_id, result, workspace)
        if isinstance(definition.operation, ContainerCommand):
            result = apply_security_policy(definition.step_id, result, workspace)
        if self._security_report_sink is not None:
            try:
                self._security_report_sink(run, definition.step_id, workspace, result)
            except Exception:
                logger.exception(
                    "security finding ingestion failed for run %s step %s",
                    run.id,
                    definition.step_id,
                )
        log_buffer.flush_redaction()
        log_buffer.flush()
        live_step = next(
            item
            for item in run.stage(stage_definition_id).steps
            if item.step_definition_id == definition.step_id
        )
        for stream, final_content in (
            ("stdout", result.stdout),
            ("stderr", result.stderr),
        ):
            streamed_content = getattr(live_step, stream)
            was_streamed = getattr(result, f"{stream}_streamed")
            final_truncated = getattr(result, f"{stream}_truncated")
            if final_content == streamed_content:
                continue
            if was_streamed and final_truncated:
                # The callback is authoritative; the executor result is only a
                # bounded preview with a synthetic truncation marker.
                continue
            if not live_step.logs_truncated and final_content.startswith(
                streamed_content
            ):
                missing = final_content[len(streamed_content) :]
                if missing:
                    on_output(stream, missing)
                    live_step = next(
                        item
                        for item in run.stage(stage_definition_id).steps
                        if item.step_definition_id == definition.step_id
                    )
            elif streamed_content.startswith(final_content):
                # The final capture is a prefix already durably observed.
                continue
            elif not streamed_content:
                on_output(stream, final_content)
            elif final_content:
                on_output(
                    stream,
                    "\n[SDLC] executor final output differed from streamed output; "
                    "preserving final diagnostic capture\n" + final_content,
                )
        log_buffer.close()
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
            logs_truncated=step.logs_truncated or log_buffer.quota_reached,
        )
        run = run.replace_stage(stage.replace_step(step))
        if result.outputs:
            run = run.with_outputs(result.outputs)
        if result.skipped:
            run = record_step_skipped(run, stage_definition_id, definition.step_id)
        elif result.succeeded:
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

    def _append_preview(self, current: str, chunk: str) -> tuple[str, bool]:
        combined = (current + chunk).encode("utf-8")
        if len(combined) <= self._log_preview_max_bytes:
            return combined.decode("utf-8"), False
        marker = b"\n[SDLC] in-memory log preview truncated; use log cursor API\n"
        budget = max(0, self._log_preview_max_bytes - len(marker))
        return (
            combined[:budget].decode("utf-8", errors="ignore") + marker.decode("utf-8"),
            True,
        )

    @staticmethod
    def _condition_matches(definition: StepDefinition, workspace: Path) -> bool:
        base = workspace
        if (
            isinstance(definition.operation, ContainerCommand)
            and definition.operation.working_directory
        ):
            base = workspace / definition.operation.working_directory
        required = all((base / path).is_file() for path in definition.if_files_all)
        absent = all(
            not (base / path).exists() for path in definition.if_files_none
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
        complete = all(
            step.status in SUCCESSFUL_TERMINAL_STATUSES
            or (
                step.status is ExecutionStatus.FAILED
                and definitions[step.step_definition_id].continue_on_error
            )
            for step in stage.steps
        )
        if not complete:
            return run
        target = (
            ExecutionStatus.FAILED
            if any(step.status is ExecutionStatus.FAILED for step in stage.steps)
            else ExecutionStatus.PASSED
        )
        return run.replace_stage(transition(stage, target))

    @classmethod
    def _stage_can_continue(cls, run: PipelineRun, stage_definition_id: str) -> bool:
        stage = run.stage(stage_definition_id)
        if stage.status in SUCCESSFUL_TERMINAL_STATUSES:
            return True
        if stage.status is not ExecutionStatus.FAILED:
            return False
        definition = run.resolved_definition.stage(stage_definition_id)
        definitions = {step.step_id: step for step in definition.steps}
        return all(
            step.status in SUCCESSFUL_TERMINAL_STATUSES
            or (
                step.status is ExecutionStatus.FAILED
                and definitions[step.step_definition_id].continue_on_error
            )
            for step in stage.steps
        )

    @staticmethod
    def _finalize_run(run: PipelineRun) -> PipelineRun:
        if run.status in {ExecutionStatus.PASSED, ExecutionStatus.FAILED}:
            return run
        target = (
            ExecutionStatus.FAILED
            if any(stage.status is ExecutionStatus.FAILED for stage in run.stages)
            else ExecutionStatus.PASSED
        )
        return transition(run, target)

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
        self,
        runs: PipelineRunRepositoryPort,
        engine: PipelineExecutionEngine,
        max_concurrent_runs: int = 4,
        workspaces: RunWorkspacePort | None = None,
        cleanup_after_run: bool = False,
        runtime_cleanup: Callable[[EntityId], Awaitable[None]] | None = None,
    ) -> None:
        self._runs = runs
        self._engine = engine
        self._capacity = asyncio.Semaphore(max_concurrent_runs)
        self._workspaces = workspaces
        self._cleanup_after_run = cleanup_after_run
        self._runtime_cleanup = runtime_cleanup

    async def execute(self, run_id: EntityId) -> PipelineRun:
        return await self.execute_claimed(self.claim(run_id))

    def claim(self, run_id: EntityId) -> PipelineRun:
        run = self._runs.claim(run_id)
        if run is None:
            if self._runs.get(run_id) is None:
                raise EntityNotFoundError("pipeline run", run_id)
            raise ConflictError("pipeline run is already claimed or terminal")
        return run

    def prepare_retry_workspace(
        self, source_run_id: EntityId, retry_run_id: EntityId
    ) -> None:
        if self._workspaces is None or not self._workspaces.clone(
            source_run_id, retry_run_id
        ):
            raise OperationNotReadyError(
                "source workspace is unavailable; start a new full pipeline run"
            )

    async def execute_claimed(self, run: PipelineRun) -> PipelineRun:
        try:
            async with self._capacity:
                executed = await self._engine.execute(
                    run,
                    self._runs.replace,
                    self._runs.append_step_log_entries,
                )
                self._runs.replace(executed)
                return executed
        finally:
            if self._cleanup_after_run:
                if self._runtime_cleanup is not None:
                    await self._runtime_cleanup(run.id)
                if self._workspaces is not None:
                    self._workspaces.cleanup(run.id)
