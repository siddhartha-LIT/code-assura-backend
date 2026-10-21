from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import RLock
from uuid import UUID

from app.domain.execution_jobs import ExecutionEvent, ExecutionJob, ExecutionJobStatus


class InMemoryExecutionQueueStore:
    def __init__(self) -> None:
        self._jobs: dict[UUID, ExecutionJob] = {}
        self._run_jobs: dict[UUID, UUID] = {}
        self._events: list[ExecutionEvent] = []
        self._lock = RLock()

    def enqueue(self, job: ExecutionJob) -> ExecutionJob:
        with self._lock:
            existing_id = self._run_jobs.get(job.run_id)
            if existing_id is not None:
                return self._jobs[existing_id]
            self._jobs[job.id] = job
            self._run_jobs[job.run_id] = job.id
            self._event(job, "queued")
            return job

    def get_for_organization(
        self, job_id: UUID, organization_id: UUID
    ) -> ExecutionJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job if job and job.organization_id == organization_id else None

    def get_by_run(self, run_id: UUID, organization_id: UUID) -> ExecutionJob | None:
        with self._lock:
            job_id = self._run_jobs.get(run_id)
            return (
                self.get_for_organization(job_id, organization_id) if job_id else None
            )

    def claim(
        self, worker_id: str, lease_seconds: int, per_tenant_limit: int
    ) -> ExecutionJob | None:
        now = datetime.now(UTC)
        with self._lock:
            self.recover_expired(now)
            active: dict[UUID, int] = {}
            for item in self._jobs.values():
                if item.status in {
                    ExecutionJobStatus.LEASED,
                    ExecutionJobStatus.CANCEL_REQUESTED,
                }:
                    active[item.organization_id] = (
                        active.get(item.organization_id, 0) + 1
                    )
            candidates = sorted(
                (
                    item
                    for item in self._jobs.values()
                    if item.status
                    in {ExecutionJobStatus.QUEUED, ExecutionJobStatus.RETRY_WAIT}
                    and item.available_at <= now
                    and active.get(item.organization_id, 0) < per_tenant_limit
                ),
                key=lambda item: (item.available_at, item.created_at),
            )
            if not candidates:
                return None
            job = replace(
                candidates[0],
                status=ExecutionJobStatus.LEASED,
                attempt=candidates[0].attempt + 1,
                lease_owner=worker_id,
                lease_expires_at=now + timedelta(seconds=lease_seconds),
                heartbeat_at=now,
                updated_at=now,
            )
            self._jobs[job.id] = job
            self._event(job, "claimed", {"attempt": job.attempt})
            return job

    def heartbeat(
        self, job_id: UUID, worker_id: str, fence: int, lease_seconds: int
    ) -> ExecutionJob | None:
        now = datetime.now(UTC)
        with self._lock:
            job = self._jobs.get(job_id)
            if (
                job is None
                or job.lease_owner != worker_id
                or job.attempt != fence
                or job.status
                not in {ExecutionJobStatus.LEASED, ExecutionJobStatus.CANCEL_REQUESTED}
            ):
                return None
            updated = replace(
                job,
                heartbeat_at=now,
                lease_expires_at=now + timedelta(seconds=lease_seconds),
                updated_at=now,
            )
            self._jobs[job_id] = updated
            return updated

    def complete(
        self, job_id: UUID, worker_id: str, fence: int
    ) -> ExecutionJob | None:
        return self._finish(
            job_id, worker_id, fence, ExecutionJobStatus.SUCCEEDED, None
        )

    def fail(
        self,
        job_id: UUID,
        worker_id: str,
        fence: int,
        error: str,
        retry_delay_seconds: int,
    ) -> ExecutionJob | None:
        now = datetime.now(UTC)
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.lease_owner != worker_id or job.attempt != fence:
                return None
            if job.status is ExecutionJobStatus.CANCEL_REQUESTED:
                return self._finish(
                    job_id, worker_id, fence, ExecutionJobStatus.CANCELLED, None
                )
            terminal = job.attempt >= job.max_attempts
            updated = replace(
                job,
                status=ExecutionJobStatus.FAILED
                if terminal
                else ExecutionJobStatus.RETRY_WAIT,
                available_at=now + timedelta(seconds=retry_delay_seconds),
                lease_owner=None,
                lease_expires_at=None,
                heartbeat_at=None,
                last_error=error[:2000],
                updated_at=now,
            )
            self._jobs[job_id] = updated
            self._event(
                updated,
                "failed" if terminal else "retry_scheduled",
                {"attempt": updated.attempt},
            )
            return updated

    def request_cancel(
        self, job_id: UUID, organization_id: UUID
    ) -> ExecutionJob | None:
        now = datetime.now(UTC)
        with self._lock:
            job = self.get_for_organization(job_id, organization_id)
            if job is None:
                return None
            updated = job.request_cancellation(now)
            self._jobs[job_id] = updated
            if updated != job:
                self._event(updated, "cancellation_requested")
            return updated

    def recover_expired(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        recovered = 0
        with self._lock:
            for job in tuple(self._jobs.values()):
                if (
                    job.status
                    not in {
                        ExecutionJobStatus.LEASED,
                        ExecutionJobStatus.CANCEL_REQUESTED,
                    }
                    or job.lease_expires_at is None
                    or job.lease_expires_at > now
                ):
                    continue
                if job.status is ExecutionJobStatus.CANCEL_REQUESTED:
                    status = ExecutionJobStatus.CANCELLED
                else:
                    status = (
                        ExecutionJobStatus.FAILED
                        if job.attempt >= job.max_attempts
                        else ExecutionJobStatus.QUEUED
                    )
                updated = replace(
                    job,
                    status=status,
                    lease_owner=None,
                    lease_expires_at=None,
                    heartbeat_at=None,
                    available_at=now,
                    last_error="worker lease expired",
                    updated_at=now,
                )
                self._jobs[job.id] = updated
                self._event(
                    updated,
                    "lease_expired",
                    {"requeued": status is ExecutionJobStatus.QUEUED},
                )
                recovered += 1
        return recovered

    def _finish(
        self,
        job_id: UUID,
        worker_id: str,
        fence: int,
        status: ExecutionJobStatus,
        error: str | None,
    ) -> ExecutionJob | None:
        now = datetime.now(UTC)
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.lease_owner != worker_id or job.attempt != fence:
                return None
            if job.status is ExecutionJobStatus.CANCEL_REQUESTED:
                status = ExecutionJobStatus.CANCELLED
            updated = replace(
                job,
                status=status,
                lease_owner=None,
                lease_expires_at=None,
                heartbeat_at=None,
                last_error=error,
                updated_at=now,
            )
            self._jobs[job_id] = updated
            self._event(updated, status.value)
            return updated

    def _event(
        self,
        job: ExecutionJob,
        event_type: str,
        payload: dict[str, object] | None = None,
    ) -> None:
        self._events.append(
            ExecutionEvent(
                job.organization_id, job.id, job.run_id, event_type, payload or {}
            )
        )
