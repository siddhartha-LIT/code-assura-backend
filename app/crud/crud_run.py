"""SQL-backed repository adapter for the Runs module."""

from collections.abc import Callable

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, EntityNotFoundError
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
from app.domain.runs.models import (
    PendingStepLogEntry,
    PipelineRun,
    StageRun,
    StepLogEntry,
    StepRun,
)
from app.domain.runs.status import ExecutionStatus
from app.models.pipeline import PipelineConfigVersionModel
from app.models.run import (
    PipelineRunModel,
    StageRunModel,
    StepLogEntryModel,
    StepRunModel,
)

# ---------------------------------------------------------------------------
# Row <-> Domain mapping helpers
# ---------------------------------------------------------------------------


def _step_to_domain(
    row: StepRunModel,
    stage_run_id: EntityId,
    log_rows: list[StepLogEntryModel],
) -> StepRun:
    log_entries = tuple(
        StepLogEntry(
            id=EntityId(item.id),
            pipeline_run_id=EntityId(item.pipeline_run_id),
            step_run_id=EntityId(item.step_run_id),
            sequence=item.sequence,
            run_sequence=item.run_sequence,
            stream=item.stream,
            content=item.content,
            created_at=item.created_at,
        )
        for item in log_rows
    )
    structured_stdout = "".join(
        item.content for item in log_entries if item.stream == "stdout"
    )
    structured_stderr = "".join(
        item.content for item in log_entries if item.stream == "stderr"
    )
    return StepRun(
        id=EntityId(row.id),
        stage_run_id=stage_run_id,
        step_definition_id=row.step_definition_id,
        status=ExecutionStatus(row.status),
        started_at=row.started_at,
        finished_at=row.finished_at,
        exit_code=row.exit_code,
        stdout=row.stdout + structured_stdout,
        stderr=row.stderr + structured_stderr,
        legacy_stdout=row.stdout,
        legacy_stderr=row.stderr,
        log_entries=log_entries,
        logs_truncated=row.log_sequence > len(log_entries),
    )


def _stage_to_domain(
    row: StageRunModel,
    step_rows: list[StepRunModel],
    log_rows_by_step: dict[str, list[StepLogEntryModel]],
    pipeline_run_id: EntityId,
) -> StageRun:
    stage_id = EntityId(row.id)
    steps = tuple(
        _step_to_domain(s, stage_id, log_rows_by_step.get(s.id, [])) for s in step_rows
    )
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
    log_rows_by_step: dict[str, list[StepLogEntryModel]],
) -> PipelineRun:
    run_id = EntityId(run_row.id)
    stages = tuple(
        _stage_to_domain(
            stage_row,
            step_rows_by_stage.get(stage_row.id, []),
            log_rows_by_step,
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
                log_sequence=(step.log_entries[-1].sequence if step.log_entries else 0),
            )
            session.add(step_row)
            session.add_all(
                StepLogEntryModel(
                    id=str(entry.id),
                    pipeline_run_id=str(run.id),
                    step_run_id=str(step.id),
                    sequence=entry.sequence,
                    run_sequence=entry.run_sequence,
                    stream=entry.stream,
                    content=entry.content,
                    created_at=entry.created_at,
                )
                for entry in step.log_entries
            )


# ---------------------------------------------------------------------------
# SqlPipelineRunRepository
# ---------------------------------------------------------------------------


class SqlPipelineRunRepository:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        run_log_max_bytes: int = 104_857_600,
        step_log_max_bytes: int = 10_485_760,
        detail_log_entry_limit: int = 2_000,
    ) -> None:
        self._session_factory = session_factory
        self._run_log_max_bytes = run_log_max_bytes
        self._step_log_max_bytes = step_log_max_bytes
        self._detail_log_entry_limit = detail_log_entry_limit

    def _reconstruct(self, session: Session, run_row: PipelineRunModel) -> PipelineRun:
        """Load a full PipelineRun aggregate from its flat rows."""
        # Load config version
        config_row = session.get(PipelineConfigVersionModel, run_row.config_version_id)
        config_version = _config_row_to_domain(config_row)

        # Load resolved definition
        resolved_row = (
            session.query(ResolvedDefinitionModel)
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
            session.query(StageRunModel)
            .filter(StageRunModel.pipeline_run_id == run_row.id)
            .all()
        )
        stage_ids = [row.id for row in stage_rows]
        step_rows = (
            session.query(StepRunModel)
            .filter(StepRunModel.stage_run_id.in_(stage_ids))
            .all()
            if stage_ids
            else []
        )
        step_rows_by_stage: dict[str, list[StepRunModel]] = {}
        for step_row in step_rows:
            step_rows_by_stage.setdefault(step_row.stage_run_id, []).append(step_row)
        step_ids = [row.id for row in step_rows]

        log_rows_by_step: dict[str, list[StepLogEntryModel]] = {}
        if step_ids:
            ranked = (
                select(
                    StepLogEntryModel.id.label("id"),
                    func.row_number()
                    .over(
                        partition_by=StepLogEntryModel.step_run_id,
                        order_by=StepLogEntryModel.sequence.desc(),
                    )
                    .label("entry_rank"),
                )
                .where(StepLogEntryModel.step_run_id.in_(step_ids))
                .subquery()
            )
            log_rows = (
                session.query(StepLogEntryModel)
                .join(ranked, ranked.c.id == StepLogEntryModel.id)
                .filter(ranked.c.entry_rank <= self._detail_log_entry_limit)
                .order_by(
                    StepLogEntryModel.step_run_id,
                    StepLogEntryModel.sequence,
                )
                .all()
            )
            for log_row in log_rows:
                log_rows_by_step.setdefault(log_row.step_run_id, []).append(log_row)

        return _run_to_domain(
            run_row,
            config_version,
            resolved_definition,
            stage_rows,
            step_rows_by_stage,
            log_rows_by_step,
        )

    def add(self, run: PipelineRun) -> None:
        with self._session_factory() as session:
            _save_run_rows(session, run)
            session.commit()

    def claim(self, run_id: EntityId) -> PipelineRun | None:
        """Atomically move exactly one PENDING run to QUEUED."""
        with self._session_factory() as session:
            result = session.execute(
                update(PipelineRunModel)
                .where(
                    PipelineRunModel.id == str(run_id),
                    PipelineRunModel.status == ExecutionStatus.PENDING.value,
                )
                .values(status=ExecutionStatus.QUEUED.value)
            )
            if result.rowcount != 1:
                session.rollback()
                return None
            session.commit()
            run_row = session.get(PipelineRunModel, str(run_id))
            return self._reconstruct(session, run_row)

    def replace(self, run: PipelineRun) -> None:
        """Update only this run's existing rows; never delete/reinsert children."""
        with self._session_factory() as session:
            run_row = session.get(PipelineRunModel, str(run.id))
            if run_row is None:
                raise EntityNotFoundError("pipeline run", run.id)
            terminal = {
                ExecutionStatus.PASSED.value,
                ExecutionStatus.FAILED.value,
                ExecutionStatus.CANCELLED.value,
            }
            if run_row.status in terminal and run_row.status != run.status.value:
                raise ConflictError("terminal pipeline run status cannot regress")
            run_row.runtime_outputs = dict(run.runtime_outputs)
            run_row.status = run.status.value
            run_row.started_at = run.started_at
            run_row.finished_at = run.finished_at
            for stage in run.stages:
                stage_row = session.get(StageRunModel, str(stage.id))
                if stage_row is None or stage_row.pipeline_run_id != str(run.id):
                    raise EntityNotFoundError("stage run", stage.id)
                stage_row.status = stage.status.value
                stage_row.started_at = stage.started_at
                stage_row.finished_at = stage.finished_at
                for step in stage.steps:
                    step_row = session.get(StepRunModel, str(step.id))
                    if step_row is None or step_row.stage_run_id != str(stage.id):
                        raise EntityNotFoundError("step run", step.id)
                    step_row.status = step.status.value
                    step_row.started_at = step.started_at
                    step_row.finished_at = step.finished_at
                    step_row.exit_code = step.exit_code
                    # New runs persist output only in append-only log rows.
                    # Legacy blobs remain writable for historical/no-log rows.
                    if step_row.log_sequence == 0:
                        step_row.stdout = step.stdout
                        step_row.stderr = step.stderr
            session.commit()

    def normalize_release_eligible_status(self, run: PipelineRun) -> None:
        """Persist the narrowly validated FAILED-to-PASSED release transition."""
        with self._session_factory() as session:
            run_row = session.get(PipelineRunModel, str(run.id))
            if run_row is None:
                raise EntityNotFoundError("pipeline run", run.id)
            if run_row.status == ExecutionStatus.PASSED.value:
                return
            if (
                run_row.status != ExecutionStatus.FAILED.value
                or run.status is not ExecutionStatus.PASSED
            ):
                raise ConflictError("invalid release status normalization")
            run_row.status = ExecutionStatus.PASSED.value
            session.commit()

    def append_step_log_entries(
        self,
        run_id: EntityId,
        stage_run_id: EntityId,
        step_run_id: EntityId,
        entries: tuple[PendingStepLogEntry, ...],
    ) -> tuple[StepLogEntry, ...]:
        if not entries:
            return ()
        if any(entry.step_run_id != step_run_id for entry in entries):
            raise ValueError("step log entry belongs to another step run")
        if len({entry.id for entry in entries}) != len(entries):
            raise ValueError("one log batch cannot contain duplicate record ids")
        with self._session_factory() as session:
            run_row = (
                session.query(PipelineRunModel)
                .filter(PipelineRunModel.id == str(run_id))
                .with_for_update()
                .one_or_none()
            )
            if run_row is None:
                raise EntityNotFoundError("pipeline run", run_id)
            step_row = (
                session.query(StepRunModel)
                .join(StageRunModel, StepRunModel.stage_run_id == StageRunModel.id)
                .filter(
                    StepRunModel.id == str(step_run_id),
                    StepRunModel.stage_run_id == str(stage_run_id),
                    StageRunModel.pipeline_run_id == str(run_id),
                )
                .with_for_update()
                .one_or_none()
            )
            if step_row is None:
                raise EntityNotFoundError("step run", step_run_id)
            ids = [str(entry.id) for entry in entries]
            existing_rows = (
                session.query(StepLogEntryModel)
                .filter(StepLogEntryModel.id.in_(ids))
                .all()
            )
            existing = {row.id: row for row in existing_rows}
            persisted: list[StepLogEntry] = []
            for entry in entries:
                row = existing.get(str(entry.id))
                if row is not None:
                    if (
                        row.pipeline_run_id != str(run_id)
                        or row.step_run_id != str(step_run_id)
                        or row.stream != entry.stream
                        or row.content != entry.content
                    ):
                        raise ValueError(
                            "log record id was reused for different content"
                        )
                else:
                    content_bytes = len(entry.content.encode("utf-8"))
                    if step_row.log_bytes + content_bytes > self._step_log_max_bytes:
                        raise ValueError("configured step log quota exceeded")
                    if run_row.log_bytes + content_bytes > self._run_log_max_bytes:
                        raise ValueError("configured pipeline run log quota exceeded")
                    step_row.log_sequence += 1
                    run_row.log_sequence += 1
                    step_row.log_bytes += content_bytes
                    run_row.log_bytes += content_bytes
                    row = StepLogEntryModel(
                        id=str(entry.id),
                        pipeline_run_id=str(run_id),
                        step_run_id=str(step_run_id),
                        sequence=step_row.log_sequence,
                        run_sequence=run_row.log_sequence,
                        stream=entry.stream,
                        content=entry.content,
                        created_at=entry.created_at,
                    )
                    session.add(row)
                persisted.append(
                    StepLogEntry(
                        id=EntityId(row.id),
                        pipeline_run_id=run_id,
                        step_run_id=step_run_id,
                        sequence=row.sequence,
                        run_sequence=row.run_sequence,
                        stream=row.stream,
                        content=row.content,
                        created_at=row.created_at,
                    )
                )
            session.commit()
            return tuple(persisted)

    def list_log_entries(
        self,
        run_id: EntityId,
        after_sequence: int,
        limit: int,
        step_run_id: EntityId | None = None,
        stage_run_id: EntityId | None = None,
    ) -> tuple[tuple[StepLogEntry, ...], bool]:
        with self._session_factory() as session:
            if session.get(PipelineRunModel, str(run_id)) is None:
                raise EntityNotFoundError("pipeline run", run_id)
            if stage_run_id is not None:
                scoped_stage = (
                    session.query(StageRunModel.id)
                    .filter(
                        StageRunModel.id == str(stage_run_id),
                        StageRunModel.pipeline_run_id == str(run_id),
                    )
                    .first()
                )
                if scoped_stage is None:
                    raise EntityNotFoundError("stage run", stage_run_id)
            if step_run_id is not None:
                scoped_step = (
                    session.query(StepRunModel.id, StepRunModel.stage_run_id)
                    .join(StageRunModel, StepRunModel.stage_run_id == StageRunModel.id)
                    .filter(
                        StepRunModel.id == str(step_run_id),
                        StageRunModel.pipeline_run_id == str(run_id),
                    )
                    .first()
                )
                if scoped_step is None:
                    raise EntityNotFoundError("step run", step_run_id)
                if stage_run_id is not None and scoped_step.stage_run_id != str(
                    stage_run_id
                ):
                    raise EntityNotFoundError("step run", step_run_id)
            query = session.query(StepLogEntryModel).filter(
                StepLogEntryModel.pipeline_run_id == str(run_id),
                StepLogEntryModel.run_sequence > after_sequence,
            )
            if step_run_id is not None:
                query = query.filter(StepLogEntryModel.step_run_id == str(step_run_id))
            elif stage_run_id is not None:
                query = query.join(
                    StepRunModel, StepLogEntryModel.step_run_id == StepRunModel.id
                ).filter(StepRunModel.stage_run_id == str(stage_run_id))
            rows = query.order_by(StepLogEntryModel.run_sequence).limit(limit + 1).all()
            return (
                tuple(
                    StepLogEntry(
                        id=EntityId(row.id),
                        pipeline_run_id=EntityId(row.pipeline_run_id),
                        step_run_id=EntityId(row.step_run_id),
                        sequence=row.sequence,
                        run_sequence=row.run_sequence,
                        stream=row.stream,
                        content=row.content,
                        created_at=row.created_at,
                    )
                    for row in rows[:limit]
                ),
                len(rows) > limit,
            )

    def get(self, run_id: EntityId) -> PipelineRun | None:
        with self._session_factory() as session:
            run_row = session.get(PipelineRunModel, str(run_id))
            if run_row is None:
                return None
            return self._reconstruct(session, run_row)

    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineRun, ...], int]:
        with self._session_factory() as session:
            query = session.query(PipelineRunModel).filter(
                PipelineRunModel.pipeline_id == str(pipeline_id)
            )
            total = query.count()
            run_rows = (
                query.order_by(PipelineRunModel.created_at.desc())
                .offset(offset)
                .limit(limit)
                .all()
            )
            return tuple(self._reconstruct(session, row) for row in run_rows), total
