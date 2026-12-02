from dataclasses import replace
from datetime import UTC, datetime

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
)
from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.runs.models import (
    PendingStepLogEntry,
    PipelineRun,
    StageRun,
    StepLogEntry,
    StepRun,
)
from app.domain.runs.orchestration import (
    cancel_run,
    record_step_failed,
    record_step_skipped,
)
from app.domain.runs.status import TERMINAL_STATUSES, ExecutionStatus
from app.services.execution.security import SecretRedactor
from app.services.ports import (
    PipelineConfigRepositoryPort,
    PipelineRepositoryPort,
    PipelineRunRepositoryPort,
    ResolvedDefinitionRepositoryPort,
)


class PipelineRunService:
    def __init__(
        self,
        runs: PipelineRunRepositoryPort,
        pipelines: PipelineRepositoryPort,
        configs: PipelineConfigRepositoryPort,
        definitions: ResolvedDefinitionRepositoryPort,
    ) -> None:
        self._runs = runs
        self._pipelines = pipelines
        self._configs = configs
        self._definitions = definitions

    def create(
        self,
        pipeline_id: EntityId,
        config_version_id: EntityId | None = None,
        source_commit: str | None = None,
        source_branch: str | None = None,
        repository_id: EntityId | None = None,
        trigger_type: str | None = None,
        triggered_by: str | None = None,
        commit_author: str | None = None,
        commit_message: str | None = None,
        commit_timestamp: datetime | None = None,
        pull_request_number: int | None = None,
    ) -> PipelineRun:
        # Run creation materializes PENDING runtime state only. Command
        # execution starts separately through POST /runs/{run_id}/execute.
        pipeline = self._pipelines.get(pipeline_id)
        if pipeline is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        selected_config_id = config_version_id or pipeline.current_config_version_id
        if selected_config_id is None:
            raise OperationNotReadyError("pipeline has no published configuration")
        config = self._configs.get(selected_config_id)
        if config is None:
            raise EntityNotFoundError(
                "pipeline configuration version", selected_config_id
            )
        if config.pipeline_id != pipeline_id:
            raise ConflictError("configuration version belongs to another pipeline")
        definition = self._definitions.get_by_config_version(selected_config_id)
        if definition is None:
            raise OperationNotReadyError("pipeline configuration has not been resolved")

        run_id = new_entity_id()
        stage_runs: list[StageRun] = []
        for stage_definition in sorted(definition.stages, key=lambda item: item.order):
            stage_run_id = new_entity_id()
            steps = tuple(
                StepRun(
                    stage_run_id=stage_run_id,
                    step_definition_id=step.step_id,
                )
                for step in sorted(stage_definition.steps, key=lambda item: item.order)
            )
            stage_runs.append(
                StageRun(
                    pipeline_run_id=run_id,
                    stage_definition_id=stage_definition.stage_id,
                    steps=steps,
                    id=stage_run_id,
                )
            )
        run = PipelineRun(
            pipeline_id=pipeline_id,
            config_version=config,
            resolved_definition=definition,
            stages=tuple(stage_runs),
            source_commit=source_commit,
            source_branch=source_branch,
            repository_id=repository_id,
            trigger_type=trigger_type,
            triggered_by=triggered_by,
            commit_author=commit_author,
            commit_message=commit_message,
            commit_timestamp=commit_timestamp,
            pull_request_number=pull_request_number,
            id=run_id,
        )
        self._runs.add(run)
        return run

    def get(self, run_id: EntityId) -> PipelineRun:
        run = self._runs.get(run_id)
        if run is None:
            raise EntityNotFoundError("pipeline run", run_id)
        return run

    def retry_stage(self, run_id: EntityId, stage_definition_id: str) -> PipelineRun:
        """Create an immutable retry run beginning at one failed stage."""
        source = self.get(run_id)
        if source.status not in TERMINAL_STATUSES:
            raise ConflictError("pipeline run must be terminal before retrying a stage")
        try:
            selected = source.stage(stage_definition_id)
        except DomainValidationError as exc:
            raise EntityNotFoundError("stage run", stage_definition_id) from exc
        if selected.status is not ExecutionStatus.FAILED:
            raise ConflictError("only a failed stage can be retried")

        retry_stage_ids = self._retry_stage_ids(source, stage_definition_id)
        retry = self.create(
            pipeline_id=source.pipeline_id,
            config_version_id=source.config_version.id,
            source_commit=source.source_commit,
            source_branch=source.source_branch,
            repository_id=source.repository_id,
            trigger_type=source.trigger_type,
            triggered_by=source.triggered_by,
            commit_author=source.commit_author,
            commit_message=source.commit_message,
            commit_timestamp=source.commit_timestamp,
            pull_request_number=source.pull_request_number,
        )
        retry = replace(retry, runtime_outputs=source.runtime_outputs)
        for stage in retry.stages:
            if stage.stage_definition_id in retry_stage_ids:
                continue
            for step in stage.steps:
                retry = record_step_skipped(
                    retry, stage.stage_definition_id, step.step_definition_id
                )
        self._runs.replace(retry)
        return retry

    @staticmethod
    def _retry_stage_ids(run: PipelineRun, selected_stage_id: str) -> set[str]:
        definition = run.resolved_definition
        if not definition.groups:
            selected = {selected_stage_id}
            changed = True
            while changed:
                changed = False
                for stage in definition.stages:
                    if stage.stage_id not in selected and selected.intersection(
                        stage.depends_on
                    ):
                        selected.add(stage.stage_id)
                        changed = True
            return selected

        selected_group = next(
            group
            for group in definition.groups
            if any(stage.stage_id == selected_stage_id for stage in group.stages)
        )
        retry_groups = {selected_group.group_id}
        changed = True
        while changed:
            changed = False
            for group in definition.groups:
                if group.group_id not in retry_groups and retry_groups.intersection(
                    group.depends_on
                ):
                    retry_groups.add(group.group_id)
                    changed = True

        selected_stage = definition.stage(selected_stage_id)
        selected_stages = {
            stage.stage_id
            for stage in selected_group.stages
            if stage.order >= selected_stage.order
        }
        changed = True
        while changed:
            changed = False
            for stage in selected_group.stages:
                is_downstream = selected_stages.intersection(stage.depends_on)
                if stage.stage_id not in selected_stages and is_downstream:
                    selected_stages.add(stage.stage_id)
                    changed = True
        return selected_stages | {
            stage.stage_id
            for group in definition.groups
            if group.group_id in retry_groups
            and group.group_id != selected_group.group_id
            for stage in group.stages
        }

    def cancel(self, run_id: EntityId) -> PipelineRun:
        run = self.get(run_id)
        if (
            run.status in TERMINAL_STATUSES
            and run.status is not ExecutionStatus.CANCELLED
        ):
            return run
        cancelled = cancel_run(run)
        self._runs.replace(cancelled)
        return cancelled

    def fail_active_execution(self, run_id: EntityId, message: str) -> PipelineRun:
        """Fail the active step when a runner exception escapes the engine."""
        run = self.get(run_id)
        if run.status in TERMINAL_STATUSES:
            return run
        active_stage = next(
            (stage for stage in run.stages if stage.status is ExecutionStatus.RUNNING),
            None,
        )
        active_step = (
            next(
                (
                    step
                    for step in active_stage.steps
                    if step.status is ExecutionStatus.RUNNING
                ),
                None,
            )
            if active_stage is not None
            else None
        )
        if active_stage is None or active_step is None:
            return run
        failed_step = replace(
            active_step,
            stderr=active_step.stderr + message.rstrip() + "\n",
            exit_code=1,
        )
        run = run.replace_stage(active_stage.replace_step(failed_step))
        failed = record_step_failed(
            run,
            active_stage.stage_definition_id,
            active_step.step_definition_id,
        )
        self._runs.replace(failed)
        return failed

    def record_delivery_stage(
        self,
        run_id: EntityId,
        stage_definition_id: str,
        status: ExecutionStatus,
        message: str,
        log_stream: str | None = None,
    ) -> PipelineRun:
        """Persist the real project-delivery outcome on the existing CD card."""
        run = self.get(run_id)
        stage = run.stage(stage_definition_id)
        now = datetime.now(UTC)
        started_at = (
            stage.started_at
            if stage.status is ExecutionStatus.RUNNING and stage.started_at is not None
            else now
        )
        finished_at = now if status in TERMINAL_STATUSES else None
        steps = tuple(
            replace(
                step,
                status=status,
                started_at=(
                    step.started_at
                    if stage.status is ExecutionStatus.RUNNING
                    and step.started_at is not None
                    else now
                ),
                finished_at=finished_at,
                exit_code=(
                    0
                    if status in {ExecutionStatus.PASSED, ExecutionStatus.SKIPPED}
                    else 1
                )
                if status in TERMINAL_STATUSES
                else None,
                stdout=(message + "\n") if status is not ExecutionStatus.FAILED else "",
                stderr=(message + "\n") if status is ExecutionStatus.FAILED else "",
            )
            for step in stage.steps
        )
        updated_stage = replace(
            stage,
            status=status,
            started_at=started_at,
            finished_at=finished_at,
            steps=steps,
        )
        updated = run.replace_stage(updated_stage)
        self._runs.replace(updated)
        stream = log_stream or (
            "stderr" if status is ExecutionStatus.FAILED else "stdout"
        )
        if stream not in {"stdout", "stderr"}:
            raise ValueError("delivery log stream must be stdout or stderr")
        content = SecretRedactor().redact(f"[{status.value}] {message.rstrip()}\n")
        for step in updated_stage.steps:
            latest = step.log_entries[-1] if step.log_entries else None
            if (
                latest is not None
                and latest.stream == stream
                and latest.content == content
            ):
                continue
            self._runs.append_step_log_entries(
                run_id,
                updated_stage.id,
                step.id,
                (
                    PendingStepLogEntry(
                        step_run_id=step.id, stream=stream, content=content
                    ),
                ),
            )
        return self.get(run_id)

    def mark_release_eligible_passed(self, run_id: EntityId) -> PipelineRun:
        """Persist PASSED when every CI failure is explicitly non-blocking."""
        from app.services.release_eligibility import is_release_eligible_run

        run = self.get(run_id)
        if run.status is ExecutionStatus.PASSED:
            return run
        if not is_release_eligible_run(run):
            raise OperationNotReadyError("pipeline run has blocking CI failures")
        updated = replace(run, status=ExecutionStatus.PASSED)
        self._runs.normalize_release_eligible_status(updated)
        return updated

    def fail_pending_delivery(self, run_id: EntityId, message: str) -> PipelineRun:
        run = self.get(run_id)
        cd_stage_ids = {
            "deployment_precheck",
            "migration_precheck",
            "run_migration_job",
            "migration_verification",
            "deploy_application",
            "revision_verification",
            "deployment_status_validation",
            "health_check",
            "approval_gate",
            "promotion_readiness",
        }
        active = next(
            (
                stage
                for stage in run.stages
                if stage.stage_definition_id in cd_stage_ids
                and stage.status is ExecutionStatus.RUNNING
            ),
            None,
        )
        return self.record_delivery_stage(
            run_id,
            active.stage_definition_id if active else "deployment_precheck",
            ExecutionStatus.FAILED,
            message,
        )

    def list(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineRun, ...], int]:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        return self._runs.list_by_pipeline(pipeline_id, offset, limit)

    def logs(
        self,
        run_id: EntityId,
        after_sequence: int,
        limit: int,
        step_run_id: EntityId | None = None,
        stage_run_id: EntityId | None = None,
    ) -> tuple[tuple[StepLogEntry, ...], bool]:
        return self._runs.list_log_entries(
            run_id,
            after_sequence,
            limit,
            step_run_id=step_run_id,
            stage_run_id=stage_run_id,
        )

    def stage(self, run_id: EntityId, stage_definition_id: str) -> StageRun:
        run = self.get(run_id)
        for stage in run.stages:
            if stage.stage_definition_id == stage_definition_id:
                return stage
        raise EntityNotFoundError("stage run", stage_definition_id)

    def step(
        self, run_id: EntityId, stage_definition_id: str, step_definition_id: str
    ) -> StepRun:
        stage = self.stage(run_id, stage_definition_id)
        for step in stage.steps:
            if step.step_definition_id == step_definition_id:
                return step
        raise EntityNotFoundError("step run", step_definition_id)
