import asyncio
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import ConflictError
from app.crud.crud_pipeline import (
    SqlPipelineConfigRepository,
    SqlPipelineRepository,
    SqlResolvedDefinitionRepository,
)
from app.crud.crud_run import SqlPipelineRunRepository
from app.crud.memory import InMemoryPipelineRunRepository
from app.db.base import Base
from app.domain.pipelines.models import Pipeline
from app.domain.runs.models import PendingStepLogEntry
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
from app.services.execution.engine import (
    PipelineExecutionEngine,
    PipelineExecutionService,
)
from app.services.execution.locks import LocalDeploymentTargetLock
from app.services.execution.results import CommandExecutionResult
from app.services.execution.workspace import LocalRunWorkspace
from tests.task3.conftest import make_run


class ConcurrentExecutor:
    def __init__(self) -> None:
        self.active = 0
        self.maximum = 0

    async def execute(self, command, workspace, on_output=None):
        self.active += 1
        self.maximum = max(self.maximum, self.active)
        started = datetime.now(UTC)
        output = f"run={workspace.name}\n"
        if on_output is not None:
            on_output("stdout", output)
        await asyncio.sleep(0.02)
        self.active -= 1
        return CommandExecutionResult(
            output, "", 0, started, datetime.now(UTC)
        )


def test_same_run_is_atomically_claimed_once(two_stage_run, tmp_path) -> None:
    store = InMemoryPipelineRunRepository()
    store.add(two_stage_run)
    service = PipelineExecutionService(
        store,
        PipelineExecutionEngine(ConcurrentExecutor(), LocalRunWorkspace(tmp_path)),
        max_concurrent_runs=2,
    )

    async def execute_twice():
        return await asyncio.gather(
            service.execute(two_stage_run.id),
            service.execute(two_stage_run.id),
            return_exceptions=True,
        )

    results = asyncio.run(execute_twice())
    assert sum(isinstance(item, ConflictError) for item in results) == 1
    assert sum(not isinstance(item, Exception) for item in results) == 1


def test_sql_claim_is_atomic_and_log_append_is_step_scoped(
    two_stage_run, tmp_path
) -> None:
    database = create_engine(
        f"sqlite:///{tmp_path / 'runs.db'}",
        connect_args={"check_same_thread": False},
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
    session = factory()
    SqlPipelineRepository(session).add(
        Pipeline(id=two_stage_run.pipeline_id, project_id=uuid4(), name="atomic")
    )
    SqlPipelineConfigRepository(session).add(two_stage_run.config_version)
    SqlResolvedDefinitionRepository(session).add(two_stage_run.resolved_definition)
    session.close()
    repository = SqlPipelineRunRepository(factory)
    repository.add(two_stage_run)

    with ThreadPoolExecutor(max_workers=2) as workers:
        claims = list(
            workers.map(lambda _index: repository.claim(two_stage_run.id), range(2))
        )

    assert sum(claim is not None for claim in claims) == 1
    stage = two_stage_run.stages[0]
    step = stage.steps[0]
    first = PendingStepLogEntry(
        step_run_id=step.id, stream="stdout", content="first\n"
    )
    repository.append_step_log_entries(
        two_stage_run.id, stage.id, step.id, (first,)
    )
    repository.append_step_log_entries(
        two_stage_run.id, stage.id, step.id, (first,)
    )
    repository.append_step_log_entries(
        two_stage_run.id,
        stage.id,
        step.id,
        (
            PendingStepLogEntry(
                step_run_id=step.id,
                stream="stderr",
                content="warning\n",
            ),
        ),
    )
    persisted = repository.get(two_stage_run.id)
    persisted_step = persisted.stages[0].steps[0]
    assert persisted_step.stdout == "first\n"
    assert persisted_step.stderr == "warning\n"
    database.dispose()


def test_different_runs_execute_concurrently_with_scoped_logs(
    two_stage_run, tmp_path
) -> None:
    other = make_run(two_stage_run.resolved_definition.stages)
    store = InMemoryPipelineRunRepository()
    store.add(two_stage_run)
    store.add(other)
    executor = ConcurrentExecutor()
    service = PipelineExecutionService(
        store,
        PipelineExecutionEngine(executor, LocalRunWorkspace(tmp_path)),
        max_concurrent_runs=2,
    )

    async def execute_both():
        return await asyncio.gather(
            service.execute(two_stage_run.id), service.execute(other.id)
        )

    first, second = asyncio.run(execute_both())
    assert executor.maximum == 2
    for run, unrelated in ((first, second), (second, first)):
        logs = "".join(step.stdout for stage in run.stages for step in stage.steps)
        assert str(run.id) in logs
        assert str(unrelated.id) not in logs


def test_runtime_outputs_remain_scoped_to_each_run(two_stage_run) -> None:
    other = make_run(two_stage_run.resolved_definition.stages)
    store = InMemoryPipelineRunRepository()
    store.add(two_stage_run.with_outputs((("image_ref", "run-a"),)))
    store.add(other.with_outputs((("image_ref", "run-b"),)))

    assert store.get(two_stage_run.id).output_values()["image_ref"] == "run-a"
    assert store.get(other.id).output_values()["image_ref"] == "run-b"


def test_workspace_and_cleanup_are_exactly_run_scoped(two_stage_run, tmp_path) -> None:
    other = make_run(two_stage_run.resolved_definition.stages)
    workspaces = LocalRunWorkspace(tmp_path)
    first = workspaces.prepare(two_stage_run.id)
    second = workspaces.prepare(other.id)
    (first / ".sdlc" / "venv").mkdir(parents=True)
    (second / ".sdlc" / "venv").mkdir(parents=True)

    assert first != second
    assert (first / ".sdlc" / "venv") != (second / ".sdlc" / "venv")
    workspaces.cleanup(two_stage_run.id)
    assert not first.exists()
    assert second.exists()


def test_same_deployment_target_serializes_and_different_targets_overlap() -> None:
    locks = LocalDeploymentTargetLock()
    active = defaultdict(int)
    same_target_maximum = 0
    total_maximum = 0

    async def worker(target: str) -> None:
        nonlocal same_target_maximum, total_maximum
        async with locks.acquire(target):
            active[target] += 1
            same_target_maximum = max(same_target_maximum, active[target])
            total_maximum = max(total_maximum, sum(active.values()))
            await asyncio.sleep(0.02)
            active[target] -= 1

    async def exercise() -> None:
        await asyncio.gather(
            worker("target-a"), worker("target-a"), worker("target-b")
        )

    asyncio.run(exercise())
    assert same_target_maximum == 1
    assert total_maximum == 2
