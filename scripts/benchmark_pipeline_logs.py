"""Measure append-only log persistence against an explicitly isolated PostgreSQL DB."""

import json
import os
import statistics
import time
import tracemalloc
from uuid import uuid4

from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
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
from tests.task3.conftest import command_step, make_run


def main() -> None:
    if os.environ.get("RUN_POSTGRES_LOG_TESTS") != "1":
        raise SystemExit(
            "RUN_POSTGRES_LOG_TESTS=1 is required for the isolated benchmark"
        )
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    factory = sessionmaker(bind=engine)
    repository = SqlPipelineRunRepository(factory)
    run = make_run(
        (
            StageDefinition(
                stage_id="benchmark",
                name="Benchmark",
                order=0,
                steps=(command_step("log-volume"),),
            ),
        )
    )
    project = Project(name=f"log-benchmark-{uuid4()}")
    session = factory()
    SqlProjectRepository(session).add(project)
    SqlPipelineRepository(session).add(
        Pipeline(
            id=run.pipeline_id,
            project_id=project.id,
            name=f"log-benchmark-{uuid4()}",
        )
    )
    SqlPipelineConfigRepository(session).add(run.config_version)
    SqlResolvedDefinitionRepository(session).add(run.resolved_definition)
    session.close()
    repository.add(run)
    stage = run.stages[0]
    step = stage.steps[0]

    commits = 0

    def count_commit(_session) -> None:
        nonlocal commits
        commits += 1

    event.listen(factory.class_, "after_commit", count_commit)
    with engine.connect() as connection:
        wal_start = connection.scalar(text("select pg_current_wal_lsn()"))

    tracemalloc.start()
    started = time.perf_counter()
    expected_ids = set()
    for offset in range(0, 10_000, 50):
        batch = tuple(
            PendingStepLogEntry(
                step_run_id=step.id,
                stream="stdout" if index % 2 == 0 else "stderr",
                content=f"scanner-result-{index:05d} " + "x" * 180 + "\n",
            )
            for index in range(offset, offset + 50)
        )
        expected_ids.update(str(entry.id) for entry in batch)
        repository.append_step_log_entries(run.id, stage.id, step.id, batch)
    write_seconds = time.perf_counter() - started
    _current, peak_memory = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    cursor = 0
    observed_ids: list[str] = []
    cursor_latencies_ms: list[float] = []
    while True:
        page_started = time.perf_counter()
        page, has_more = repository.list_log_entries(run.id, cursor, 250, step.id)
        cursor_latencies_ms.append((time.perf_counter() - page_started) * 1_000)
        observed_ids.extend(str(entry.id) for entry in page)
        if page:
            cursor = page[-1].run_sequence
        if not has_more:
            break

    with factory() as session:
        persisted = session.scalar(
            select(func.count())
            .select_from(StepLogEntryModel)
            .where(StepLogEntryModel.pipeline_run_id == str(run.id))
        )
        wal_bytes = session.scalar(
            text("select pg_wal_lsn_diff(pg_current_wal_lsn(), :start)"),
            {"start": str(wal_start)},
        )
    event.remove(factory.class_, "after_commit", count_commit)
    engine.dispose()

    result = {
        "records_emitted": 10_000,
        "records_persisted": persisted,
        "records_observed_by_cursor": len(observed_ids),
        "dropped_records": len(expected_ids - set(observed_ids)),
        "duplicate_records": len(observed_ids) - len(set(observed_ids)),
        "commit_count": commits,
        "write_seconds": round(write_seconds, 3),
        "records_per_second": round(10_000 / write_seconds, 1),
        "wal_bytes": int(wal_bytes),
        "peak_python_bytes": peak_memory,
        "cursor_pages": len(cursor_latencies_ms),
        "cursor_latency_mean_ms": round(statistics.mean(cursor_latencies_ms), 3),
        "cursor_latency_p95_ms": round(
            statistics.quantiles(cursor_latencies_ms, n=20)[18], 3
        ),
        "cursor_latency_max_ms": round(max(cursor_latencies_ms), 3),
    }
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
