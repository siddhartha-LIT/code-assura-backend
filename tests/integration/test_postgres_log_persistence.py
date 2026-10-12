import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.crud.crud_pipeline import (
    SqlPipelineConfigRepository,
    SqlPipelineRepository,
    SqlResolvedDefinitionRepository,
)
from app.crud.crud_project import SqlProjectRepository
from app.crud.crud_run import SqlPipelineRunRepository
from app.domain.pipelines.definitions import StageDefinition
from app.domain.pipelines.models import Pipeline
from app.domain.projects.models import Project
from app.domain.runs.models import PendingStepLogEntry
from app.models.run import StepLogEntryModel
from app.services.execution import LocalRunWorkspace
from app.services.execution.engine import PipelineExecutionEngine
from tests.task3.conftest import command_step, make_run

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_LOG_TESTS") != "1",
    reason="requires an explicitly isolated PostgreSQL database",
)


@pytest.fixture
def repository():
    database_url = os.environ["TEST_POSTGRES_DATABASE_URL"]
    engine = create_engine(database_url, pool_pre_ping=True)
    factory = sessionmaker(bind=engine)
    yield engine, factory, SqlPipelineRunRepository(factory)
    engine.dispose()


def _persist_run(factory, *, steps=1):
    definition = StageDefinition(
        stage_id="postgres-logs",
        name="PostgreSQL logs",
        order=0,
        steps=tuple(
            command_step(f"writer-{index}", order=index) for index in range(steps)
        ),
    )
    run = make_run((definition,))
    project = Project(name=f"postgres-log-{uuid4()}")
    session = factory()
    SqlProjectRepository(session).add(project)
    SqlPipelineRepository(session).add(
        Pipeline(
            id=run.pipeline_id,
            project_id=project.id,
            name=f"postgres-log-{uuid4()}",
        )
    )
    SqlPipelineConfigRepository(session).add(run.config_version)
    SqlResolvedDefinitionRepository(session).add(run.resolved_definition)
    session.close()
    return run


def test_same_step_concurrency_retry_and_cursor_are_lossless(repository) -> None:
    _engine, factory, runs = repository
    run = _persist_run(factory)
    runs.add(run)
    stage = run.stages[0]
    step = stage.steps[0]

    batches = tuple(
        tuple(
            PendingStepLogEntry(
                step_run_id=step.id,
                stream="stdout" if index % 2 == 0 else "stderr",
                content=f"writer-{writer}-line-{index}\n",
            )
            for index in range(100)
        )
        for writer in range(2)
    )
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = tuple(
            workers.map(
                lambda batch: runs.append_step_log_entries(
                    run.id, stage.id, step.id, batch
                ),
                batches,
            )
        )

    retried = runs.append_step_log_entries(run.id, stage.id, step.id, batches[0])
    assert [entry.id for entry in retried] == [entry.id for entry in results[0]]

    with factory() as session:
        rows = session.scalars(
            select(StepLogEntryModel)
            .where(StepLogEntryModel.pipeline_run_id == str(run.id))
            .order_by(StepLogEntryModel.run_sequence)
        ).all()
        assert (
            session.scalar(
                select(func.count())
                .select_from(StepLogEntryModel)
                .where(StepLogEntryModel.pipeline_run_id == str(run.id))
            )
            == 200
        )
    assert [row.sequence for row in rows] == list(range(1, 201))
    assert [row.run_sequence for row in rows] == list(range(1, 201))
    assert len({row.id for row in rows}) == 200

    cursor = 0
    observed = []
    while True:
        page, has_more = runs.list_log_entries(run.id, cursor, 37, step.id)
        observed.extend(page)
        if page:
            cursor = page[-1].run_sequence
        if not has_more:
            break
    assert [str(entry.id) for entry in observed] == [row.id for row in rows]


def test_different_steps_and_runs_remain_isolated(repository) -> None:
    _engine, factory, runs = repository
    first = _persist_run(factory, steps=2)
    second = _persist_run(factory)
    runs.add(first)
    runs.add(second)
    work = []
    for run in (first, second):
        for step in run.stages[0].steps:
            entries = tuple(
                PendingStepLogEntry(
                    step_run_id=step.id,
                    stream="stdout",
                    content=f"{run.id}:{step.id}:{index}\n",
                )
                for index in range(25)
            )
            work.append((run, step, entries))

    def persist(item):
        run, step, entries = item
        return runs.append_step_log_entries(run.id, run.stages[0].id, step.id, entries)

    with ThreadPoolExecutor(max_workers=3) as workers:
        tuple(workers.map(persist, work))

    first_entries, _ = runs.list_log_entries(first.id, 0, 100)
    second_entries, _ = runs.list_log_entries(second.id, 0, 100)
    assert len(first_entries) == 50
    assert len(second_entries) == 25
    assert {entry.pipeline_run_id for entry in first_entries} == {first.id}
    assert {entry.pipeline_run_id for entry in second_entries} == {second.id}


def test_commit_ack_loss_retry_and_transaction_rollback(repository) -> None:
    engine, factory, runs = repository
    run = _persist_run(factory)
    runs.add(run)
    stage = run.stages[0]
    step = stage.steps[0]

    class AckLossSession(Session):
        lose_next_ack = True

        def commit(self) -> None:
            super().commit()
            if type(self).lose_next_ack:
                type(self).lose_next_ack = False
                raise ConnectionError("simulated acknowledgment loss")

    ack_factory = sessionmaker(bind=engine, class_=AckLossSession)
    ack_runs = SqlPipelineRunRepository(ack_factory)
    stable = PendingStepLogEntry(
        step_run_id=step.id, stream="stdout", content="committed once\n"
    )
    with pytest.raises(ConnectionError, match="acknowledgment loss"):
        ack_runs.append_step_log_entries(run.id, stage.id, step.id, (stable,))
    acknowledged = ack_runs.append_step_log_entries(
        run.id, stage.id, step.id, (stable,)
    )
    assert len(acknowledged) == 1

    new_entry = PendingStepLogEntry(
        step_run_id=step.id, stream="stdout", content="must roll back\n"
    )
    reused_id = PendingStepLogEntry(
        id=stable.id,
        step_run_id=step.id,
        stream="stdout",
        content="different content\n",
    )
    with pytest.raises(ValueError, match="reused"):
        runs.append_step_log_entries(run.id, stage.id, step.id, (new_entry, reused_id))
    page, _ = runs.list_log_entries(run.id, 0, 100)
    assert [entry.content for entry in page] == ["committed once\n"]


def test_cancelled_execution_flushes_pending_output_to_postgres(
    repository, tmp_path
) -> None:
    _engine, factory, runs = repository
    run = _persist_run(factory)
    runs.add(run)

    class BlockingExecutor:
        def __init__(self) -> None:
            self.started = asyncio.Event()

        async def execute(self, _command, _workspace, on_output=None):
            if on_output is not None:
                on_output("stdout", "persisted before graceful cancellation\n")
            self.started.set()
            await asyncio.Event().wait()

    executor = BlockingExecutor()
    pipeline_engine = PipelineExecutionEngine(
        executor,
        LocalRunWorkspace(tmp_path),
        log_flush_interval_seconds=60,
    )

    async def exercise() -> None:
        task = asyncio.create_task(
            pipeline_engine.execute(
                run,
                output_checkpoint=lambda run_id, stage_id, step_id, entries: (
                    runs.append_step_log_entries(run_id, stage_id, step_id, entries)
                ),
            )
        )
        await executor.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    page, _ = runs.list_log_entries(run.id, 0, 100)
    assert [entry.content for entry in page] == [
        "persisted before graceful cancellation\n"
    ]
