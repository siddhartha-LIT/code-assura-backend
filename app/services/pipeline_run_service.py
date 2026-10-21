from datetime import datetime

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
)
from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.runs.models import PipelineRun, StageRun, StepLogEntry, StepRun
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
