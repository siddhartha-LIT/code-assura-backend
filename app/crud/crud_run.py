"""SQL-backed repository adapter for the Runs module."""

from sqlalchemy.orm import Session

from app.crud.crud_pipeline import (
    ResolvedDefinitionModel,
    _resolved_from_json,
)
from app.domain.common.identifiers import EntityId
from app.domain.pipelines.definitions import ResolvedPipelineDefinition
from app.domain.pipelines.models import (
    PipelineConfigVersion,
    PipelineDefinitionMode,
)
from app.domain.runs.models import PipelineRun, StageRun, StepRun
from app.domain.runs.status import ExecutionStatus
from app.models.pipeline import PipelineConfigVersionModel
from app.models.run import (
    PipelineRunModel,
    StageRunModel,
    StepRunModel,
)

# ---------------------------------------------------------------------------
# Row <-> Domain mapping helpers
# ---------------------------------------------------------------------------


def _step_to_domain(row: StepRunModel, stage_run_id: EntityId) -> StepRun:
    return StepRun(
        id=EntityId(row.id),
        stage_run_id=stage_run_id,
        step_definition_id=row.step_definition_id,
        status=ExecutionStatus(row.status),
        started_at=row.started_at,
        finished_at=row.finished_at,
        exit_code=row.exit_code,
        stdout=row.stdout,
        stderr=row.stderr,
    )


def _stage_to_domain(
    row: StageRunModel, step_rows: list[StepRunModel], pipeline_run_id: EntityId
) -> StageRun:
    stage_id = EntityId(row.id)
    steps = tuple(_step_to_domain(s, stage_id) for s in step_rows)
    return StageRun(
        id=stage_id,
        pipeline_run_id=pipeline_run_id,
        stage_definition_id=row.stage_definition_id,
        steps=steps,
        status=ExecutionStatus(row.status),
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


def _config_row_to_domain(row: PipelineConfigVersionModel) -> PipelineConfigVersion:
    return PipelineConfigVersion(
        id=EntityId(row.id),
        pipeline_id=EntityId(row.pipeline_id),
        version=row.version,
        definition_mode=PipelineDefinitionMode(row.definition_mode),
        canonical_definition=row.canonical_definition,
        content_hash=row.content_hash,
        schema_version=row.schema_version,
        created_at=row.created_at,
    )


def _run_to_domain(
    run_row: PipelineRunModel,
    config_version: PipelineConfigVersion,
    resolved_definition: ResolvedPipelineDefinition,
    stage_rows: list[StageRunModel],
    step_rows_by_stage: dict[str, list[StepRunModel]],
) -> PipelineRun:
    run_id = EntityId(run_row.id)
    stages = tuple(
        _stage_to_domain(
            stage_row,
            step_rows_by_stage.get(stage_row.id, []),
            run_id,
        )
        for stage_row in stage_rows
    )
    return PipelineRun(
        id=run_id,
        pipeline_id=EntityId(run_row.pipeline_id),
        config_version=config_version,
        resolved_definition=resolved_definition,
        stages=stages,
        source_commit=run_row.source_commit,
        source_branch=run_row.source_branch,
        repository_id=run_row.repository_id,
        trigger_type=run_row.trigger_type,
        triggered_by=run_row.triggered_by,
        commit_author=run_row.commit_author,
        commit_message=run_row.commit_message,
        commit_timestamp=run_row.commit_timestamp,
        pull_request_number=run_row.pull_request_number,
        runtime_outputs=tuple(sorted((run_row.runtime_outputs or {}).items())),
        status=ExecutionStatus(run_row.status),
        started_at=run_row.started_at,
        finished_at=run_row.finished_at,
        created_at=run_row.created_at,
    )


# ---------------------------------------------------------------------------
# Domain -> Row helpers
# ---------------------------------------------------------------------------


def _save_run_rows(session: Session, run: PipelineRun) -> None:
    """Persist the run, its stages, and their steps as flat rows."""
    run_row = PipelineRunModel(
        id=str(run.id),
        pipeline_id=str(run.pipeline_id),
        config_version_id=str(run.config_version.id),
        source_commit=run.source_commit,
        source_branch=run.source_branch,
        repository_id=run.repository_id,
        trigger_type=run.trigger_type,
        triggered_by=run.triggered_by,
        commit_author=run.commit_author,
        commit_message=run.commit_message,
        commit_timestamp=run.commit_timestamp,
        pull_request_number=run.pull_request_number,
        runtime_outputs=dict(run.runtime_outputs),
        status=run.status.value,
        started_at=run.started_at,
        finished_at=run.finished_at,
        created_at=run.created_at,
    )
    session.add(run_row)

    for stage in run.stages:
        stage_row = StageRunModel(
            id=str(stage.id),
            pipeline_run_id=str(run.id),
            stage_definition_id=stage.stage_definition_id,
            status=stage.status.value,
            started_at=stage.started_at,
            finished_at=stage.finished_at,
        )
        session.add(stage_row)

        for step in stage.steps:
            step_row = StepRunModel(
                id=str(step.id),
                stage_run_id=str(stage.id),
                step_definition_id=step.step_definition_id,
                status=step.status.value,
                started_at=step.started_at,
                finished_at=step.finished_at,
                exit_code=step.exit_code,
                stdout=step.stdout,
                stderr=step.stderr,
            )
            session.add(step_row)


# ---------------------------------------------------------------------------
# SqlPipelineRunRepository
# ---------------------------------------------------------------------------


class SqlPipelineRunRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _reconstruct(self, run_row: PipelineRunModel) -> PipelineRun:
        """Load a full PipelineRun aggregate from its flat rows."""
        # Load config version
        config_row = self._session.get(
            PipelineConfigVersionModel, run_row.config_version_id
        )
        config_version = _config_row_to_domain(config_row)

        # Load resolved definition
        resolved_row = (
            self._session.query(ResolvedDefinitionModel)
            .filter(
                ResolvedDefinitionModel.config_version_id == run_row.config_version_id
            )
            .first()
        )
        resolved_definition = _resolved_from_json(
            resolved_row.id, resolved_row.config_version_id, resolved_row.resolved_yaml
        )

        # Load stages and steps
        stage_rows = (
            self._session.query(StageRunModel)
            .filter(StageRunModel.pipeline_run_id == run_row.id)
            .all()
        )
        step_rows_by_stage: dict[str, list[StepRunModel]] = {}
        for stage_row in stage_rows:
            step_rows = (
                self._session.query(StepRunModel)
                .filter(StepRunModel.stage_run_id == stage_row.id)
                .all()
            )
            step_rows_by_stage[stage_row.id] = step_rows

        return _run_to_domain(
            run_row, config_version, resolved_definition, stage_rows, step_rows_by_stage
        )

    def add(self, run: PipelineRun) -> None:
        _save_run_rows(self._session, run)
        self._session.commit()

    def replace(self, run: PipelineRun) -> None:
        """Delete the old run aggregate and re-insert the updated one."""
        run_row = self._session.get(PipelineRunModel, str(run.id))
        if run_row:
            # Delete children first (steps -> stages -> run)
            stage_rows = (
                self._session.query(StageRunModel)
                .filter(StageRunModel.pipeline_run_id == str(run.id))
                .all()
            )
            for stage_row in stage_rows:
                self._session.query(StepRunModel).filter(
                    StepRunModel.stage_run_id == stage_row.id
                ).delete()
            self._session.query(StageRunModel).filter(
                StageRunModel.pipeline_run_id == str(run.id)
            ).delete()
            self._session.delete(run_row)
            self._session.flush()

        _save_run_rows(self._session, run)
        self._session.commit()

    def get(self, run_id: EntityId) -> PipelineRun | None:
        run_row = self._session.get(PipelineRunModel, str(run_id))
        if run_row is None:
            return None
        return self._reconstruct(run_row)

    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineRun, ...], int]:
        query = self._session.query(PipelineRunModel).filter(
            PipelineRunModel.pipeline_id == str(pipeline_id)
        )
        total = query.count()
        run_rows = (
            query.order_by(PipelineRunModel.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return tuple(self._reconstruct(r) for r in run_rows), total
