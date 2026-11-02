import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
)
from app.crud.crud_execution import SqlExecutionQueueStore
from app.crud.memory import InMemoryPipelineRunRepository
from app.crud.memory_execution import InMemoryExecutionQueueStore
from app.domain.execution_jobs import ExecutionJob, ExecutionJobStatus
from app.domain.pipelines.definitions import BuiltInActionReference, ContainerCommand
from app.domain.runs.status import ExecutionStatus
from app.models.execution import ExecutionEventModel, ExecutionJobModel
from app.services.execution.actions import _azure_not_configured
from app.services.execution.docker import (
    DockerContainerExecutor,
    DockerOnlyCommandExecutor,
)
from app.services.execution.results import CommandExecutionResult
from app.services.execution_queue_service import (
    ExecutionQueueService,
    ExecutionWorker,
    ExistingEngineRunner,
)
from app.services.pipeline_run_service import PipelineRunService


class BlockingRunner:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.stopped = asyncio.Event()

    def request_for(self, job):
        return SimpleNamespace(run_id=job.run_id)

    async def execute(self, _request) -> None:
        self.started.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.stopped.set()


class FailingRunner:
    def request_for(self, job):
        return SimpleNamespace(run_id=job.run_id)

    async def execute(self, _request) -> None:
        raise RuntimeError("client_secret=must-not-escape")


class OrderingSession:
    def __init__(self) -> None:
        self.job_flushed = False
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def scalar(self, _query):
        return None

    def execute(self, _query):
        ownership = SimpleNamespace(project_id=str(uuid4()), pipeline_id=str(uuid4()))
        return SimpleNamespace(one_or_none=lambda: ownership)

    def add(self, row) -> None:
        if isinstance(row, ExecutionEventModel):
            assert self.job_flushed, "event added before its parent job was flushed"
        assert isinstance(row, (ExecutionJobModel, ExecutionEventModel))

    def flush(self) -> None:
        self.job_flushed = True

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        raise AssertionError("successful enqueue must not roll back")


def test_sql_enqueue_flushes_parent_job_before_queued_event() -> None:
    session = OrderingSession()
    store = SqlExecutionQueueStore(lambda: session)
    job = ExecutionJob(organization_id=uuid4(), run_id=uuid4())

    assert store.enqueue(job) == job
    assert session.job_flushed and session.committed


def _worker(service, runner) -> ExecutionWorker:
    return ExecutionWorker(
        service, runner, "worker-test", control_interval_seconds=0.01
    )


def test_heartbeat_failure_stops_active_execution() -> None:
    async def scenario() -> None:
        service = ExecutionQueueService(InMemoryExecutionQueueStore())
        service.enqueue(uuid4(), uuid4())
        runner = BlockingRunner()
        worker = _worker(service, runner)
        original = service.heartbeat

        def lose_lease(*_args, **_kwargs):
            raise ConflictError("lease lost")

        service.heartbeat = lose_lease  # type: ignore[method-assign]
        assert await worker.run_once(cleanup_timeout=1)
        assert runner.started.is_set() and runner.stopped.is_set()
        service.heartbeat = original  # type: ignore[method-assign]

    asyncio.run(scenario())


def test_cancellation_and_shutdown_stop_active_execution_without_success() -> None:
    async def cancellation() -> None:
        store = InMemoryExecutionQueueStore()
        service = ExecutionQueueService(store)
        queued = service.enqueue(uuid4(), uuid4())
        runner = BlockingRunner()
        task = asyncio.create_task(_worker(service, runner).run_once(cleanup_timeout=1))
        await runner.started.wait()
        service.cancel(queued.organization_id, queued.id)
        await task
        final = service.get_for_run(queued.organization_id, queued.run_id)
        assert final.status is ExecutionJobStatus.CANCELLED
        assert runner.stopped.is_set()

    async def shutdown() -> None:
        store = InMemoryExecutionQueueStore()
        service = ExecutionQueueService(store)
        queued = service.enqueue(uuid4(), uuid4())
        runner = BlockingRunner()
        stop = asyncio.Event()
        task = asyncio.create_task(
            _worker(service, runner).run_once(stop, cleanup_timeout=1)
        )
        await runner.started.wait()
        stop.set()
        await task
        final = service.get_for_run(queued.organization_id, queued.run_id)
        assert final.status is ExecutionJobStatus.RETRY_WAIT
        assert runner.stopped.is_set()

    asyncio.run(cancellation())
    asyncio.run(shutdown())


def test_fencing_rejects_stale_completion_and_cross_tenant_cancel() -> None:
    service = ExecutionQueueService(InMemoryExecutionQueueStore(), lease_seconds=1)
    organization_id = uuid4()
    queued = service.enqueue(organization_id, uuid4())
    claimed = service.claim("worker-a")
    assert claimed is not None
    with pytest.raises(ConflictError):
        service.complete(claimed.id, "worker-a", claimed.attempt + 1)
    with pytest.raises(EntityNotFoundError):
        service.cancel(uuid4(), queued.id)


def test_docker_socket_capability_is_denied_without_invoking_docker(
    tmp_path: Path,
) -> None:
    command = ContainerCommand(
        image="scanner:stable", argv=("scan", "."), mount_docker_socket=True
    )
    result = asyncio.run(DockerContainerExecutor().execute(command, tmp_path))
    assert result.exit_code is None
    assert "Docker socket access is not an authorized" in result.stderr


def test_disabled_runner_fails_closed() -> None:
    from app.services.execution_queue_service import ExistingEngineRunner

    runner = ExistingEngineRunner(None, None, None, None)
    with pytest.raises(OperationNotReadyError, match="isolated execution runner"):
        runner.request_for(SimpleNamespace())


def test_worker_failure_is_redacted_in_persistent_job_state() -> None:
    async def scenario() -> None:
        service = ExecutionQueueService(InMemoryExecutionQueueStore())
        queued = service.enqueue(uuid4(), uuid4())
        await _worker(service, FailingRunner()).run_once()
        final = service.get_for_run(queued.organization_id, queued.run_id)
        assert final.last_error is not None
        assert "must-not-escape" not in final.last_error
        assert "client_secret=***" in final.last_error

    asyncio.run(scenario())


def test_engine_exception_terminally_fails_active_pipeline_run() -> None:
    run_id = uuid4()
    execution = SimpleNamespace(
        execute=AsyncMock(side_effect=PermissionError("locked temporary context"))
    )
    runs = SimpleNamespace(
        get=lambda _run_id: SimpleNamespace(status=ExecutionStatus.RUNNING),
        fail_active_execution=Mock(),
    )
    runner = ExistingEngineRunner(execution, runs, None, None, enabled=True)

    with pytest.raises(PermissionError, match="locked temporary context"):
        asyncio.run(runner.execute(SimpleNamespace(run_id=run_id)))

    runs.fail_active_execution.assert_called_once_with(
        run_id, "Worker execution failed: PermissionError"
    )


def test_active_pipeline_step_is_failed_after_runner_exception(run_factory) -> None:
    run = run_factory(
        run_status=ExecutionStatus.RUNNING,
        stage_statuses={"compile-anything": ExecutionStatus.RUNNING},
        step_statuses={
            ("compile-anything", "do-it"): ExecutionStatus.RUNNING,
        },
    )
    repository = Mock()
    repository.get.return_value = run
    service = PipelineRunService(repository, Mock(), Mock(), Mock())

    failed = service.fail_active_execution(run.id, "Worker execution failed")

    stage = failed.stage("compile-anything")
    assert failed.status is ExecutionStatus.FAILED
    assert stage.status is ExecutionStatus.FAILED
    assert stage.steps[0].status is ExecutionStatus.FAILED
    assert stage.steps[0].exit_code == 1
    assert stage.steps[0].stderr == "Worker execution failed\n"
    repository.replace.assert_called_once_with(failed)


def test_real_delivery_timing_replaces_placeholder_timestamps(run_factory) -> None:
    old = datetime.now(UTC) - timedelta(minutes=5)
    run = run_factory(
        run_status=ExecutionStatus.PASSED,
        stage_statuses={"compile-anything": ExecutionStatus.SKIPPED},
        step_statuses={
            ("compile-anything", "do-it"): ExecutionStatus.SKIPPED,
        },
    )
    stage = run.stage("compile-anything")
    stale_step = replace(stage.steps[0], started_at=old, finished_at=old)
    stale_stage = replace(stage, steps=(stale_step,), started_at=old, finished_at=old)
    run = run.replace_stage(stale_stage)
    repository = InMemoryPipelineRunRepository()
    repository.add(run)
    service = PipelineRunService(repository, Mock(), Mock(), Mock())

    running = service.record_delivery_stage(
        run.id, "compile-anything", ExecutionStatus.RUNNING, "started"
    )
    completed = service.record_delivery_stage(
        run.id, "compile-anything", ExecutionStatus.PASSED, "completed"
    )

    running_stage = running.stage("compile-anything")
    completed_stage = completed.stage("compile-anything")
    assert running_stage.started_at > old
    assert running_stage.finished_at is None
    assert completed_stage.started_at == running_stage.started_at
    assert completed_stage.finished_at >= completed_stage.started_at
    assert completed_stage.duration_seconds < 1


def test_real_delivery_messages_are_redacted_append_only_logs(run_factory) -> None:
    run = run_factory()
    repository = InMemoryPipelineRunRepository()
    repository.add(run)
    service = PipelineRunService(repository, Mock(), Mock(), Mock())

    service.record_delivery_stage(
        run.id,
        "compile-anything",
        ExecutionStatus.RUNNING,
        "migration execution job-1 token=do-not-store",
        "stderr",
    )
    service.record_delivery_stage(
        run.id,
        "compile-anything",
        ExecutionStatus.RUNNING,
        "migration execution job-1 token=do-not-store",
        "stderr",
    )

    entries, _ = service.logs(run.id, 0, 10)
    assert len(entries) == 1
    assert entries[0].stream == "stderr"
    assert "job-1" in entries[0].content
    assert "token=***" in entries[0].content
    assert "do-not-store" not in entries[0].content


def test_unconfigured_cd_action_does_not_persist_stale_ci_placeholder() -> None:
    result = _azure_not_configured(datetime.now(UTC))

    assert result.skipped
    assert result.stdout == ""


def test_worker_entrypoint_refuses_disabled_runner(monkeypatch) -> None:
    from app.core.config import settings
    from scripts.run_execution_worker import _run

    monkeypatch.setattr(settings, "execution_runner_provider", "DISABLED")
    with pytest.raises(SystemExit, match="explicitly be LOCAL_DOCKER"):
        asyncio.run(_run(once=True, poll_seconds=0.2))


def test_worker_does_not_resolve_process_global_acr_binding() -> None:
    source = (
        Path(__file__).resolve().parents[2] / "scripts" / "run_execution_worker.py"
    ).read_text(encoding="utf-8")

    assert "_acr_binding_blockers" not in source
    assert "settings.acr_registry_resource_id" not in source
    assert "Registry ownership is resolved per run" in source


def test_worker_readiness_heartbeat_continues_during_long_execution(
    monkeypatch,
) -> None:
    from scripts import run_execution_worker

    async def scenario() -> None:
        calls = 0
        shutdown = asyncio.Event()
        started = asyncio.Event()
        state = run_execution_worker._HeartbeatState()

        async def heartbeat(*_args):
            nonlocal calls
            calls += 1
            if calls == 2:
                shutdown.set()
            return True

        monkeypatch.setattr(run_execution_worker, "_heartbeat", heartbeat)
        monkeypatch.setattr(
            run_execution_worker.settings, "local_docker_heartbeat_seconds", 0
        )
        await run_execution_worker._maintain_heartbeat(
            SimpleNamespace(),
            "worker-test",
            "token",
            SimpleNamespace(),
            shutdown,
            started,
            state,
        )
        assert started.is_set()
        assert state.healthy
        assert calls == 2

    asyncio.run(scenario())


def test_registry_image_scan_uses_token_environment_without_docker_socket(
    tmp_path: Path, monkeypatch
) -> None:
    image_reference = "crlohiyaorvionai.azurecr.io/qaops/backend:run"
    login_commands = []

    class LoginProcess:
        returncode = 0

        async def communicate(self):
            return b"short-lived-token\n", b""

    async def create_process(*args, **_kwargs):
        login_commands.append(args)
        return LoginProcess()

    class IsolatedDocker:
        def __init__(self):
            self.commands = []

        async def execute(self, command, workspace, on_output=None, execution_id=None):
            self.commands.append(command)
            now = datetime.now(UTC)
            return CommandExecutionResult("ok\n", "", 0, now, now)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_process)
    executor = DockerOnlyCommandExecutor()
    isolated = IsolatedDocker()
    executor._docker = isolated
    command = ContainerCommand(
        image="aquasec/trivy:0.58.2",
        argv=("image", "--format", "json", image_reference),
        mount_docker_socket=True,
    )
    build = BuiltInActionReference(
        "container.build",
        "1",
        (
            ("subscription_id", "component-subscription"),
            ("login_server", "crlohiyaorvionai.azurecr.io"),
            ("image_repository", "qaops/backend"),
        ),
    )
    run = SimpleNamespace(
        output_values=lambda: {"image_reference": image_reference},
        resolved_definition=SimpleNamespace(
            stages=(SimpleNamespace(steps=(SimpleNamespace(operation=build),)),)
        ),
    )

    result = asyncio.run(executor.execute_for_run(command, run, tmp_path))

    assert result.succeeded
    assert len(isolated.commands) == 2
    assert all(not item.mount_docker_socket for item in isolated.commands)
    assert all("short-lived-token" not in item.argv for item in isolated.commands)
    assert "component-subscription" in login_commands[0]


@pytest.mark.parametrize(
    "image_reference",
    (
        "other.azurecr.io/qaops/backend:run",
        "crlohiyaorvionai.azurecr.io/qaops/other:run",
    ),
)
def test_registry_image_scan_rejects_target_outside_component_snapshot(
    tmp_path: Path, monkeypatch, image_reference: str
) -> None:
    login = AsyncMock()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", login)
    build = BuiltInActionReference(
        "container.build",
        "1",
        (
            ("subscription_id", "component-subscription"),
            ("login_server", "crlohiyaorvionai.azurecr.io"),
            ("image_repository", "qaops/backend"),
        ),
    )
    run = SimpleNamespace(
        output_values=lambda: {"image_reference": image_reference},
        resolved_definition=SimpleNamespace(
            stages=(SimpleNamespace(steps=(SimpleNamespace(operation=build),)),)
        ),
    )
    command = ContainerCommand(
        image="aquasec/trivy:0.58.2",
        argv=("image", "--format", "json", image_reference),
        mount_docker_socket=True,
    )

    result = asyncio.run(
        DockerOnlyCommandExecutor().execute_for_run(command, run, tmp_path)
    )

    assert result.exit_code == 126
    assert "not authorized" in result.stderr
    login.assert_not_awaited()
