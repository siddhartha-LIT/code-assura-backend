import asyncio
import json
import logging
import time
from contextlib import suppress
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
)
from app.domain.execution_jobs import (
    ExecutionJob,
    ExecutionJobStatus,
    RunnerExecutionRequest,
)
from app.domain.runs.status import TERMINAL_STATUSES, ExecutionStatus
from app.services.execution.security import SecretRedactor

logger = logging.getLogger("orvion.execution.worker")


class ExecutionQueueStorePort(Protocol):
    def enqueue(self, job: ExecutionJob) -> ExecutionJob: ...
    def get_for_organization(
        self, job_id: UUID, organization_id: UUID
    ) -> ExecutionJob | None: ...
    def get_by_run(
        self, run_id: UUID, organization_id: UUID
    ) -> ExecutionJob | None: ...
    def claim(
        self, worker_id: str, lease_seconds: int, per_tenant_limit: int
    ) -> ExecutionJob | None: ...
    def heartbeat(
        self, job_id: UUID, worker_id: str, fence: int, lease_seconds: int
    ) -> ExecutionJob | None: ...
    def complete(
        self, job_id: UUID, worker_id: str, fence: int
    ) -> ExecutionJob | None: ...
    def fail(
        self,
        job_id: UUID,
        worker_id: str,
        fence: int,
        error: str,
        retry_delay_seconds: int,
    ) -> ExecutionJob | None: ...
    def request_cancel(
        self, job_id: UUID, organization_id: UUID
    ) -> ExecutionJob | None: ...
    def recover_expired(self, now: datetime | None = None) -> int: ...


class IsolatedRunnerPort(Protocol):
    async def execute(self, request: RunnerExecutionRequest) -> None: ...


class ExecutionQueueService:
    def __init__(
        self,
        store: ExecutionQueueStorePort,
        *,
        lease_seconds: int = 120,
        per_tenant_limit: int = 2,
        max_attempts: int = 3,
        retry_delay_seconds: int = 30,
    ) -> None:
        self._store = store
        self.lease_seconds = lease_seconds
        self.per_tenant_limit = per_tenant_limit
        self.max_attempts = max_attempts
        self.retry_delay_seconds = retry_delay_seconds

    def enqueue(self, organization_id: UUID, run_id: UUID) -> ExecutionJob:
        return self._store.enqueue(
            ExecutionJob(
                organization_id=organization_id,
                run_id=run_id,
                max_attempts=self.max_attempts,
            )
        )

    def get_for_run(self, organization_id: UUID, run_id: UUID) -> ExecutionJob:
        job = self._store.get_by_run(run_id, organization_id)
        if job is None:
            raise EntityNotFoundError("execution job", run_id)
        return job

    def cancel(self, organization_id: UUID, job_id: UUID) -> ExecutionJob:
        job = self._store.request_cancel(job_id, organization_id)
        if job is None:
            raise EntityNotFoundError("execution job", job_id)
        return job

    def claim(self, worker_id: str) -> ExecutionJob | None:
        if not worker_id.strip():
            raise ConflictError("worker identity is required")
        return self._store.claim(worker_id, self.lease_seconds, self.per_tenant_limit)

    def heartbeat(self, job_id: UUID, worker_id: str, fence: int) -> ExecutionJob:
        job = self._store.heartbeat(job_id, worker_id, fence, self.lease_seconds)
        if job is None:
            raise ConflictError("execution lease is no longer owned by this worker")
        return job

    def complete(self, job_id: UUID, worker_id: str, fence: int) -> ExecutionJob:
        job = self._store.complete(job_id, worker_id, fence)
        if job is None:
            raise ConflictError("execution lease is no longer owned by this worker")
        return job

    def fail(
        self, job_id: UUID, worker_id: str, fence: int, error: str
    ) -> ExecutionJob:
        safe_error = SecretRedactor().redact(error or "worker execution failed")[:2000]
        job = self._store.fail(
            job_id, worker_id, fence, safe_error, self.retry_delay_seconds
        )
        if job is None:
            raise ConflictError("execution lease is no longer owned by this worker")
        return job

    def recover_expired(self) -> int:
        return self._store.recover_expired(datetime.now(UTC))


class ExistingEngineRunner:
    """Compatibility adapter. It is a runner contract, not an isolation boundary."""

    def __init__(
        self,
        execution,
        runs,
        pipelines,
        projects,
        *,
        enabled=False,
        post_execution=None,
    ) -> None:
        self._execution = execution
        self._runs = runs
        self._pipelines = pipelines
        self._projects = projects
        self._enabled = enabled
        self._post_execution = post_execution

    def request_for(self, job: ExecutionJob) -> RunnerExecutionRequest:
        if not self._enabled:
            raise OperationNotReadyError(
                "isolated execution runner is not configured; "
                "legacy host execution is disabled"
            )
        run = self._runs.get(job.run_id)
        pipeline = self._pipelines.get(run.pipeline_id)
        project = self._projects.get_for_organization(
            pipeline.project_id, job.organization_id
        )
        return RunnerExecutionRequest(
            organization_id=job.organization_id,
            project_id=project.id,
            pipeline_id=pipeline.id,
            run_id=run.id,
            configuration_version_id=run.config_version.id,
            source_commit=run.source_commit,
            repository_id=run.repository_id,
            allowed_resources=("temporary-workspace",),
            approved_secret_references=(),
            execution_limits=(),
        )

    async def execute(self, request: RunnerExecutionRequest) -> None:
        # A post-execution delivery failure may be retried by the queue.  The CI
        # run is immutable once terminal, so retry only the delivery handoff.
        run = self._runs.get(request.run_id) if self._runs is not None else None
        if run is None or run.status not in TERMINAL_STATUSES:
            try:
                # Enqueueing has already atomically claimed the pipeline run and
                # moved it to QUEUED.  The durable execution-job lease is the
                # worker's ownership fence, so claiming the run a second time
                # would reject every queued job as "already claimed".
                if run is not None and run.status is ExecutionStatus.QUEUED:
                    await self._execution.execute_claimed(run)
                else:
                    await self._execution.execute(request.run_id)
            except Exception as exc:
                self._runs.fail_active_execution(
                    request.run_id,
                    f"Worker execution failed: {type(exc).__name__}",
                )
                raise
        if self._post_execution is not None:
            await self._post_execution(request)


class ExecutionWorker:
    def __init__(
        self,
        queue: ExecutionQueueService,
        runner: ExistingEngineRunner,
        worker_id: str,
        *,
        control_interval_seconds: float | None = None,
    ) -> None:
        self._queue = queue
        self._runner = runner
        self._worker_id = worker_id
        self._control_interval_seconds = control_interval_seconds

    def _log(self, event: str, job: ExecutionJob, **fields: object) -> None:
        logger.info(
            json.dumps(
                {
                    "event": event,
                    "worker_id": self._worker_id,
                    "organization_id": str(job.organization_id),
                    "job_id": str(job.id),
                    "run_id": str(job.run_id),
                    "fence": job.attempt,
                    **fields,
                },
                sort_keys=True,
            )
        )

    async def _maintain_lease(
        self, job: ExecutionJob, shutdown: asyncio.Event
    ) -> str:
        interval = self._control_interval_seconds or max(
            1.0, min(5.0, self._queue.lease_seconds / 3)
        )
        while True:
            try:
                await asyncio.wait_for(shutdown.wait(), timeout=interval)
                return "shutdown"
            except TimeoutError:
                pass
            try:
                current = self._queue.heartbeat(
                    job.id, self._worker_id, job.attempt
                )
            except Exception:
                return "lease_lost"
            if current.status is ExecutionJobStatus.CANCEL_REQUESTED:
                return "cancel_requested"

    async def run_once(
        self, shutdown: asyncio.Event | None = None, cleanup_timeout: float = 15.0
    ) -> bool:
        shutdown = shutdown or asyncio.Event()
        if shutdown.is_set():
            return False
        job = self._queue.claim(self._worker_id)
        if job is None:
            return False
        if job.status is ExecutionJobStatus.CANCEL_REQUESTED:
            self._queue.cancel(job.organization_id, job.id)
            return True
        started = time.monotonic()
        self._log("job_claimed", job, stage="queue", action="claim")
        try:
            request = self._runner.request_for(job)
        except Exception as exc:
            self._log(
                "execution_blocked",
                job,
                stage="runner",
                action="authorize",
                error_class=type(exc).__name__,
            )
            with suppress(ConflictError):
                self._queue.fail(
                    job.id,
                    self._worker_id,
                    job.attempt,
                    f"{type(exc).__name__}: runner unavailable",
                )
            return True
        execution = asyncio.create_task(self._runner.execute(request))
        monitor = asyncio.create_task(self._maintain_lease(job, shutdown))
        try:
            done, _ = await asyncio.wait(
                {execution, monitor}, return_when=asyncio.FIRST_COMPLETED
            )
            if monitor in done:
                reason = monitor.result()
                execution.cancel()
                with suppress(asyncio.CancelledError, TimeoutError):
                    await asyncio.wait_for(execution, cleanup_timeout)
                self._log(
                    "execution_stopped",
                    job,
                    stage="execution",
                    action="terminate",
                    outcome=reason,
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
                if reason == "cancel_requested":
                    with suppress(ConflictError):
                        self._queue.complete(job.id, self._worker_id, job.attempt)
                elif reason == "shutdown":
                    with suppress(ConflictError):
                        self._queue.fail(
                            job.id,
                            self._worker_id,
                            job.attempt,
                            "worker shutdown interrupted execution",
                        )
                return True
            monitor.cancel()
            try:
                await execution
            except Exception as exc:
                self._log(
                    "execution_failed",
                    job,
                    stage="execution",
                    action="execute",
                    error_class=type(exc).__name__,
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
                with suppress(ConflictError):
                    self._queue.fail(
                        job.id,
                        self._worker_id,
                        job.attempt,
                        f"{type(exc).__name__}: {exc}",
                    )
            else:
                try:
                    self._queue.complete(job.id, self._worker_id, job.attempt)
                except ConflictError:
                    self._log(
                        "stale_completion_rejected",
                        job,
                        stage="queue",
                        action="complete",
                    )
                else:
                    self._log(
                        "execution_succeeded",
                        job,
                        stage="execution",
                        action="complete",
                        duration_ms=int((time.monotonic() - started) * 1000),
                    )
        finally:
            monitor.cancel()
            with suppress(asyncio.CancelledError):
                await monitor
        return True
