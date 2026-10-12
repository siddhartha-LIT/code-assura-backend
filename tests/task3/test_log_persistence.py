import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.crud.crud_pipeline import (
    SqlPipelineConfigRepository,
    SqlPipelineRepository,
    SqlResolvedDefinitionRepository,
)
from app.crud.crud_run import SqlPipelineRunRepository
from app.db.base import Base
from app.domain.pipelines.definitions import StageDefinition
from app.domain.pipelines.models import Pipeline
from app.domain.runs.models import (
    MAX_STEP_LOG_CONTENT_LENGTH,
    PendingStepLogEntry,
    StepLogEntry,
)
from app.models.pipeline import (
    PipelineConfigVersionModel,
    PipelineModel,
    ResolvedDefinitionModel,
)
from app.models.run import (
    PipelineRunModel,
    StageRunModel,
    StepLogEntryModel,
    StepRunModel,
)
from app.schemas.mappers import pipeline_run_detail
from app.services.execution.engine import PipelineExecutionEngine
from app.services.execution.log_buffer import BufferedStepLogWriter
from app.services.execution.results import CommandExecutionResult
from app.services.execution.security import SecretRedactor
from app.services.execution.workspace import LocalRunWorkspace
from tests.task3.conftest import command_step, make_run


def _acknowledging_writer(target):
    pipeline_run_id = uuid4()
    sequence = 0

    def write(batch):
        nonlocal sequence
        persisted = tuple(
            StepLogEntry(
                id=entry.id,
                pipeline_run_id=pipeline_run_id,
                step_run_id=entry.step_run_id,
                sequence=sequence + index,
                run_sequence=sequence + index,
                stream=entry.stream,
                content=entry.content,
                created_at=entry.created_at,
            )
            for index, entry in enumerate(batch, start=1)
        )
        sequence += len(persisted)
        target(persisted)
        return persisted

    return write


def _sql_repository(tmp_path):
    database = create_engine(
        f"sqlite:///{tmp_path / 'log-persistence.db'}",
        execution_options={"schema_translate_map": {"oltp": None}},
    )
    Base.metadata.create_all(
        database,
        tables=[
            PipelineModel.__table__,
            PipelineConfigVersionModel.__table__,
            ResolvedDefinitionModel.__table__,
            PipelineRunModel.__table__,
            StageRunModel.__table__,
            StepRunModel.__table__,
            StepLogEntryModel.__table__,
        ],
    )
    factory = sessionmaker(bind=database)
    return database, factory, SqlPipelineRunRepository(factory)


def _seed_dependencies(factory, run) -> None:
    session = factory()
    SqlPipelineRepository(session).add(
        Pipeline(id=run.pipeline_id, project_id=uuid4(), name="log persistence")
    )
    SqlPipelineConfigRepository(session).add(run.config_version)
    SqlResolvedDefinitionRepository(session).add(run.resolved_definition)
    session.close()


def _single_step_run(step_id: str):
    return make_run(
        (
            StageDefinition(
                stage_id="logs",
                name="Logs",
                order=0,
                steps=(command_step(step_id),),
            ),
        )
    )


def test_thousand_mixed_lines_use_twenty_bounded_batches() -> None:
    step_id = uuid4()
    batches: list[tuple[StepLogEntry, ...]] = []

    async def exercise() -> None:
        writer = BufferedStepLogWriter(
            step_id,
            _acknowledging_writer(batches.append),
            batch_size=50,
            flush_interval_seconds=60,
        )
        for index in range(1_000):
            stream = "stdout" if index % 2 == 0 else "stderr"
            writer.append(stream, f"line-{index}\n")
        writer.close()

    asyncio.run(exercise())
    entries = tuple(entry for batch in batches for entry in batch)
    assert len(batches) == 20
    assert all(len(batch) == 50 for batch in batches)
    assert [entry.sequence for entry in entries] == list(range(1, 1_001))
    assert [entry.stream for entry in entries[:4]] == [
        "stdout",
        "stderr",
        "stdout",
        "stderr",
    ]


def test_interval_and_terminal_close_flush_partial_batches() -> None:
    batches: list[tuple[StepLogEntry, ...]] = []

    async def exercise() -> None:
        writer = BufferedStepLogWriter(
            uuid4(),
            _acknowledging_writer(batches.append),
            batch_size=50,
            flush_interval_seconds=0.01,
        )
        writer.append("stdout", "interval\n")
        await asyncio.sleep(0.03)
        writer.append("stderr", "tail\n")
        writer.close()

    asyncio.run(exercise())
    assert [[entry.content for entry in batch] for batch in batches] == [
        ["interval\n"],
        ["tail\n"],
    ]


def test_failed_timer_flush_is_retried_without_losing_tail() -> None:
    attempts = 0
    persisted: list[StepLogEntry] = []

    acknowledge = _acknowledging_writer(persisted.extend)

    def flaky_write(batch: tuple[PendingStepLogEntry, ...]):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("temporary persistence failure")
        return acknowledge(batch)

    async def exercise() -> None:
        writer = BufferedStepLogWriter(
            uuid4(), flaky_write, batch_size=50, flush_interval_seconds=0.01
        )
        writer.append("stdout", "survives\n")
        await asyncio.sleep(0.03)
        writer.close()

    asyncio.run(exercise())
    assert attempts == 2
    assert [entry.content for entry in persisted] == ["survives\n"]


def test_redaction_precedes_persistence_and_large_chunks_are_bounded() -> None:
    batches: list[tuple[StepLogEntry, ...]] = []

    async def exercise() -> None:
        writer = BufferedStepLogWriter(
            uuid4(),
            _acknowledging_writer(batches.append),
            batch_size=50,
            flush_interval_seconds=60,
            redactor=SecretRedactor("top-secret"),
        )
        writer.append(
            "stdout",
            "token=top-secret\n" + "x" * (MAX_STEP_LOG_CONTENT_LENGTH + 1),
        )
        writer.close()

    asyncio.run(exercise())
    entries = tuple(entry for batch in batches for entry in batch)
    assert "top-secret" not in "".join(entry.content for entry in entries)
    assert all(len(entry.content) <= MAX_STEP_LOG_CONTENT_LENGTH for entry in entries)
    assert len(entries) >= 2


def test_sql_batches_commit_once_each_and_do_not_rewrite_legacy_blobs(tmp_path) -> None:
    run = _single_step_run("many-lines")
    database, factory, repository = _sql_repository(tmp_path)
    _seed_dependencies(factory, run)
    repository.add(run)
    stage = run.stages[0]
    step = stage.steps[0]
    commits = 0

    def count_commit(_session) -> None:
        nonlocal commits
        commits += 1

    event.listen(factory.class_, "after_commit", count_commit)
    entries = tuple(
        PendingStepLogEntry(
            step_run_id=step.id,
            stream="stdout" if index % 2 == 0 else "stderr",
            content=f"line-{index}\n",
        )
        for index in range(1_000)
    )
    for offset in range(0, len(entries), 50):
        repository.append_step_log_entries(
            run.id, stage.id, step.id, entries[offset : offset + 50]
        )

    with factory() as session:
        row = session.get(StepRunModel, str(step.id))
        count = session.scalar(select(func.count()).select_from(StepLogEntryModel))
        assert row.stdout == ""
        assert row.stderr == ""
        assert row.log_sequence == 1_000
        assert count == 1_000
    assert commits == 20
    event.remove(factory.class_, "after_commit", count_commit)
    persisted = repository.get(run.id).stages[0].steps[0]
    assert len(persisted.log_entries) == 1_000
    assert persisted.stdout.startswith("line-0\n")
    assert persisted.stderr.startswith("line-1\n")
    database.dispose()


def test_legacy_blobs_remain_readable_and_structured_rows_do_not_duplicate(
    tmp_path,
) -> None:
    run = _single_step_run("legacy")
    stage = run.stages[0]
    legacy_step = replace(
        stage.steps[0], stdout="legacy info\n", stderr="legacy failure\n"
    )
    run = run.replace_stage(stage.replace_step(legacy_step))
    database, factory, repository = _sql_repository(tmp_path)
    _seed_dependencies(factory, run)
    repository.add(run)

    legacy = repository.get(run.id).stages[0].steps[0]
    assert legacy.stdout == "legacy info\n"
    assert legacy.stderr == "legacy failure\n"
    repository.append_step_log_entries(
        run.id,
        stage.id,
        legacy_step.id,
        (
            PendingStepLogEntry(
                step_run_id=legacy_step.id,
                stream="stdout",
                content="new info\n",
            ),
        ),
    )
    structured_run = repository.get(run.id)
    structured_step = structured_run.stages[0].steps[0]
    assert structured_step.stdout == "legacy info\nnew info\n"
    assert structured_step.stderr == "legacy failure\n"
    response = pipeline_run_detail(structured_run).stages[0].steps[0]
    assert [entry.message for entry in response.log_entries] == [
        "legacy info",
        "legacy failure",
        "new info",
    ]
    assert response.stdout.count("new info") == 1
    database.dispose()


def test_independent_buffers_never_mix_concurrent_step_output() -> None:
    first_id = uuid4()
    second_id = uuid4()
    persisted: dict = {first_id: [], second_id: []}

    async def exercise() -> None:
        first = BufferedStepLogWriter(
            first_id,
            _acknowledging_writer(persisted[first_id].extend),
            batch_size=50,
            flush_interval_seconds=60,
        )
        second = BufferedStepLogWriter(
            second_id,
            _acknowledging_writer(persisted[second_id].extend),
            batch_size=50,
            flush_interval_seconds=60,
        )
        for index in range(100):
            first.append("stdout", f"first-{index}\n")
            second.append("stderr", f"second-{index}\n")
        first.close()
        second.close()

    asyncio.run(exercise())
    assert all(entry.step_run_id == first_id for entry in persisted[first_id])
    assert all(entry.step_run_id == second_id for entry in persisted[second_id])
    assert "second" not in "".join(item.content for item in persisted[first_id])
    assert "first" not in "".join(item.content for item in persisted[second_id])


def test_structured_api_preserves_mixed_order_and_semantic_levels() -> None:
    run = _single_step_run("semantic")
    stage = run.stages[0]
    step = stage.steps[0]
    entries = (
        StepLogEntry(
            pipeline_run_id=run.id,
            step_run_id=step.id,
            sequence=1,
            run_sequence=1,
            stream="stdout",
            content="INFO started\n",
        ),
        StepLogEntry(
            pipeline_run_id=run.id,
            step_run_id=step.id,
            sequence=2,
            run_sequence=2,
            stream="stderr",
            content="WARNING scanner notice\n",
        ),
        StepLogEntry(
            pipeline_run_id=run.id,
            step_run_id=step.id,
            sequence=3,
            run_sequence=3,
            stream="stdout",
            content="ERROR build failed\n",
        ),
    )
    step = replace(
        step,
        stdout="INFO started\nERROR build failed\n",
        stderr="WARNING scanner notice\n",
        log_entries=entries,
    )
    run = run.replace_stage(stage.replace_step(step))

    response = pipeline_run_detail(run).stages[0].steps[0]
    assert [(entry.stream, entry.level) for entry in response.log_entries] == [
        ("stdout", "INFO"),
        ("stderr", "WARNING"),
        ("stdout", "ERROR"),
    ]
    assert response.stdout == "INFO started\nWARNING scanner notice\n"
    assert response.stderr == "ERROR build failed\n"


def test_executor_exception_flushes_streamed_tail_before_propagating(tmp_path) -> None:
    class ExplodingExecutor:
        async def execute(self, command, workspace, on_output=None):
            if on_output is not None:
                on_output("stdout", "last line before crash\n")
            raise RuntimeError("executor crashed")

    run = _single_step_run("crash")
    batches: list[tuple[StepLogEntry, ...]] = []

    acknowledge = _acknowledging_writer(batches.append)

    def collect(_run_id, _stage_id, _step_id, entries):
        return acknowledge(entries)

    engine = PipelineExecutionEngine(
        ExplodingExecutor(),
        LocalRunWorkspace(tmp_path),
        log_batch_size=50,
        log_flush_interval_seconds=60,
    )
    with pytest.raises(RuntimeError, match="executor crashed"):
        asyncio.run(engine.execute(run, output_checkpoint=collect))

    assert [entry.content for batch in batches for entry in batch] == [
        "last line before crash\n"
    ]


def test_cross_chunk_secret_is_redacted_before_acknowledged_persistence() -> None:
    batches = []

    async def exercise() -> None:
        writer = BufferedStepLogWriter(
            uuid4(),
            _acknowledging_writer(batches.append),
            redactor=SecretRedactor("split-secret-value"),
            flush_interval_seconds=60,
        )
        assert writer.append("stdout", "token=split-secret-") == ""
        writer.append("stdout", "value\n")
        writer.append("stderr", "postgresql://user:pass")
        writer.append("stderr", "word@db/app\n")
        writer.close()

    asyncio.run(exercise())
    content = "".join(entry.content for batch in batches for entry in batch)
    assert "split-secret-value" not in content
    assert "password" not in content
    assert "token=***" in content
    assert "postgresql://user:***@db/app" in content


def test_commit_ack_loss_retries_identical_stable_record_ids() -> None:
    attempts = 0
    committed = {}

    def lose_first_ack(batch):
        nonlocal attempts
        attempts += 1
        persisted = []
        for index, entry in enumerate(batch, start=1):
            existing = committed.get(entry.id)
            if existing is None:
                existing = StepLogEntry(
                    id=entry.id,
                    pipeline_run_id=uuid4(),
                    step_run_id=entry.step_run_id,
                    sequence=index,
                    run_sequence=index,
                    stream=entry.stream,
                    content=entry.content,
                    created_at=entry.created_at,
                )
                committed[entry.id] = existing
            persisted.append(existing)
        if attempts == 1:
            raise ConnectionError("ack lost after commit")
        return tuple(persisted)

    async def exercise() -> None:
        writer = BufferedStepLogWriter(
            uuid4(), lose_first_ack, batch_size=1, flush_interval_seconds=60
        )
        writer.append("stdout", "exactly once\n")
        writer.close()
        assert writer.metrics["retry_count"] == 1
        assert writer.metrics["persisted_entries"] == 1

    asyncio.run(exercise())
    assert attempts == 2
    assert len(committed) == 1


def test_step_quota_emits_explicit_truncation_marker() -> None:
    batches = []

    async def exercise() -> BufferedStepLogWriter:
        writer = BufferedStepLogWriter(
            uuid4(),
            _acknowledging_writer(batches.append),
            step_max_bytes=100,
            flush_interval_seconds=60,
        )
        writer.append("stdout", "x" * 200 + "\n")
        writer.close()
        return writer

    writer = asyncio.run(exercise())
    content = "".join(entry.content for batch in batches for entry in batch)
    assert writer.quota_reached is True
    assert "log output truncated" in content
    assert len(content.encode()) <= 100


def test_final_output_reconciliation_persists_missing_suffix_once(tmp_path) -> None:
    class PartialCallbackExecutor:
        async def execute(self, command, workspace, on_output=None):
            now = datetime.now(UTC)
            if on_output is not None:
                on_output("stdout", "prefix ")
            return CommandExecutionResult(
                stdout="prefix suffix\n",
                stderr="",
                exit_code=0,
                started_at=now,
                finished_at=now,
                stdout_streamed=True,
            )

    run = _single_step_run("partial-final")
    batches = []
    acknowledge = _acknowledging_writer(batches.append)

    def collect(_run_id, _stage_id, _step_id, entries):
        return acknowledge(entries)

    engine = PipelineExecutionEngine(
        PartialCallbackExecutor(),
        LocalRunWorkspace(tmp_path),
        log_flush_interval_seconds=60,
    )
    asyncio.run(engine.execute(run, output_checkpoint=collect))
    content = "".join(entry.content for batch in batches for entry in batch)
    assert content == "prefix suffix\n"
