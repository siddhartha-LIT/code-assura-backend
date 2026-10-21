import asyncio
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
)
from app.crud.memory_execution import InMemoryExecutionQueueStore
from app.domain.execution_jobs import ExecutionJobStatus
from app.domain.pipelines.definitions import ContainerCommand
from app.services.execution.docker import DockerContainerExecutor
from app.services.execution_queue_service import ExecutionQueueService, ExecutionWorker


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


def test_worker_entrypoint_refuses_disabled_runner(monkeypatch) -> None:
    from app.core.config import settings
    from scripts.run_execution_worker import _run

    monkeypatch.setattr(settings, "execution_runner_mode", "disabled")
    monkeypatch.setattr(settings, "allow_unsafe_legacy_host_execution", False)
    with pytest.raises(SystemExit, match="no isolated runner adapter"):
        asyncio.run(_run(once=True, poll_seconds=0.2))
