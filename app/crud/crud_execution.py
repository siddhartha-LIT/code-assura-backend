from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import EntityNotFoundError
from app.domain.execution_jobs import ExecutionEvent, ExecutionJob, ExecutionJobStatus
from app.models.execution import ExecutionEventModel, ExecutionJobModel
from app.models.pipeline import PipelineModel
from app.models.run import PipelineRunModel


def _job(row: ExecutionJobModel) -> ExecutionJob:
    return ExecutionJob(
        id=row.id,
        organization_id=row.organization_id,
        run_id=UUID(row.run_id),
        status=ExecutionJobStatus(row.status),
        attempt=row.attempt,
        max_attempts=row.max_attempts,
        available_at=row.available_at,
        lease_owner=row.lease_owner,
        lease_expires_at=row.lease_expires_at,
        heartbeat_at=row.heartbeat_at,
        cancellation_requested_at=row.cancellation_requested_at,
        last_error=row.last_error,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlExecutionQueueStore:
    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _event(
        session: Session,
        job: ExecutionJob,
        event_type: str,
        payload: dict[str, object] | None = None,
    ) -> None:
        event = ExecutionEvent(
            job.organization_id, job.id, job.run_id, event_type, payload or {}
        )
        session.add(
            ExecutionEventModel(
                id=event.id,
                organization_id=event.organization_id,
                job_id=event.job_id,
                run_id=str(event.run_id),
                event_type=event.event_type,
                sanitized_payload=event.sanitized_payload,
                occurred_at=event.occurred_at,
            )
        )

    def enqueue(self, job: ExecutionJob) -> ExecutionJob:
        with self._session_factory() as session:
            existing = session.scalar(
                select(ExecutionJobModel).where(
                    ExecutionJobModel.run_id == str(job.run_id)
                )
            )
            if existing:
                return _job(existing)
            ownership = session.execute(
                select(PipelineRunModel.pipeline_id, PipelineModel.project_id)
                .join(PipelineModel, PipelineModel.id == PipelineRunModel.pipeline_id)
                .where(PipelineRunModel.id == str(job.run_id))
            ).one_or_none()
            if ownership is None:
                raise EntityNotFoundError("pipeline run", job.run_id)
            try:
                session.add(
                    ExecutionJobModel(
                        id=job.id,
                        organization_id=job.organization_id,
                        project_id=ownership.project_id,
                        pipeline_id=ownership.pipeline_id,
                        run_id=str(job.run_id),
                        status=job.status.value,
                        attempt=job.attempt,
                        max_attempts=job.max_attempts,
                        available_at=job.available_at,
                        lease_owner=None,
                        lease_expires_at=None,
                        heartbeat_at=None,
                        cancellation_requested_at=None,
                        last_error=None,
                        created_at=job.created_at,
                        updated_at=job.updated_at,
                    )
                )
                # The event FK targets the job's composite tenant key. These
                # models intentionally have no ORM relationship, so make the
                # parent ordering explicit while keeping both writes atomic.
                session.flush()
                self._event(session, job, "queued")
                session.commit()
            except IntegrityError:
                session.rollback()
                existing = session.scalar(
                    select(ExecutionJobModel).where(
                        ExecutionJobModel.run_id == str(job.run_id)
                    )
                )
                if existing:
                    return _job(existing)
                raise
            return job

    def get_for_organization(
        self, job_id: UUID, organization_id: UUID
    ) -> ExecutionJob | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(ExecutionJobModel).where(
                    ExecutionJobModel.id == job_id,
                    ExecutionJobModel.organization_id == organization_id,
                )
            )
            return _job(row) if row else None

    def get_by_run(self, run_id: UUID, organization_id: UUID) -> ExecutionJob | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(ExecutionJobModel).where(
                    ExecutionJobModel.run_id == str(run_id),
                    ExecutionJobModel.organization_id == organization_id,
                )
            )
            return _job(row) if row else None

    def claim(
        self, worker_id: str, lease_seconds: int, per_tenant_limit: int
    ) -> ExecutionJob | None:
        now = datetime.now(UTC)
        with self._session_factory() as session:
            self._recover_expired(session, now)
            candidates = session.scalars(
                select(ExecutionJobModel)
                .where(
                    ExecutionJobModel.status.in_(("queued", "retry_wait")),
                    ExecutionJobModel.available_at <= now,
                )
                .order_by(ExecutionJobModel.available_at, ExecutionJobModel.created_at)
                .with_for_update(skip_locked=True)
                .limit(100)
            ).all()
            row = None
            for candidate in candidates:
                active = (
                    session.scalar(
                        select(func.count())
                        .select_from(ExecutionJobModel)
                        .where(
                            ExecutionJobModel.organization_id
                            == candidate.organization_id,
                            ExecutionJobModel.status.in_(
                                ("leased", "cancel_requested")
                            ),
                        )
                    )
                    or 0
                )
                if active < per_tenant_limit:
                    row = candidate
                    break
            if row is None:
                session.commit()
                return None
            row.status = "leased"
            row.attempt += 1
            row.lease_owner = worker_id
            row.lease_expires_at = now + timedelta(seconds=lease_seconds)
            row.heartbeat_at = now
            row.updated_at = now
            job = _job(row)
            self._event(session, job, "claimed", {"attempt": job.attempt})
            session.commit()
            return job

    def heartbeat(
        self, job_id: UUID, worker_id: str, fence: int, lease_seconds: int
    ) -> ExecutionJob | None:
        now = datetime.now(UTC)
        with self._session_factory() as session:
            row = session.get(ExecutionJobModel, job_id, with_for_update=True)
            if (
                row is None
                or row.lease_owner != worker_id
                or row.attempt != fence
                or row.status not in {"leased", "cancel_requested"}
            ):
                return None
            row.heartbeat_at = now
            row.lease_expires_at = now + timedelta(seconds=lease_seconds)
            row.updated_at = now
            session.commit()
            return _job(row)

    def complete(
        self, job_id: UUID, worker_id: str, fence: int
    ) -> ExecutionJob | None:
        return self._finish(
            job_id, worker_id, fence, ExecutionJobStatus.SUCCEEDED, None, 0
        )

    def fail(
        self,
        job_id: UUID,
        worker_id: str,
        fence: int,
        error: str,
        retry_delay_seconds: int,
    ) -> ExecutionJob | None:
        return self._finish(
            job_id, worker_id, fence, None, error, retry_delay_seconds
        )

    def _finish(
        self,
        job_id: UUID,
        worker_id: str,
        fence: int,
        final_status: ExecutionJobStatus | None,
        error: str | None,
        retry_delay: int,
    ) -> ExecutionJob | None:
        now = datetime.now(UTC)
        with self._session_factory() as session:
            row = session.get(ExecutionJobModel, job_id, with_for_update=True)
            if row is None or row.lease_owner != worker_id or row.attempt != fence:
                return None
            if row.status == ExecutionJobStatus.CANCEL_REQUESTED.value:
                row.status = ExecutionJobStatus.CANCELLED.value
                event_type = ExecutionJobStatus.CANCELLED.value
            elif final_status is None:
                terminal = row.attempt >= row.max_attempts
                row.status = "failed" if terminal else "retry_wait"
                row.available_at = now + timedelta(seconds=retry_delay)
                event_type = "failed" if terminal else "retry_scheduled"
            else:
                row.status = final_status.value
                event_type = final_status.value
            row.lease_owner = None
            row.lease_expires_at = None
            row.heartbeat_at = None
            row.last_error = error[:2000] if error else None
            row.updated_at = now
            job = _job(row)
            self._event(session, job, event_type, {"attempt": job.attempt})
            session.commit()
            return job

    def request_cancel(
        self, job_id: UUID, organization_id: UUID
    ) -> ExecutionJob | None:
        now = datetime.now(UTC)
        with self._session_factory() as session:
            row = session.scalar(
                select(ExecutionJobModel)
                .where(
                    ExecutionJobModel.id == job_id,
                    ExecutionJobModel.organization_id == organization_id,
                )
                .with_for_update()
            )
            if row is None:
                return None
            job = _job(row).request_cancellation(now)
            row.status = job.status.value
            row.cancellation_requested_at = job.cancellation_requested_at
            row.updated_at = now
            self._event(session, job, "cancellation_requested")
            session.commit()
            return job

    def recover_expired(self, now: datetime | None = None) -> int:
        with self._session_factory() as session:
            count = self._recover_expired(session, now or datetime.now(UTC))
            session.commit()
            return count

    def _recover_expired(self, session: Session, now: datetime) -> int:
        rows = session.scalars(
            select(ExecutionJobModel)
            .where(
                ExecutionJobModel.status.in_(("leased", "cancel_requested")),
                ExecutionJobModel.lease_expires_at <= now,
            )
            .with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            if row.status == "cancel_requested":
                row.status = "cancelled"
            else:
                row.status = "failed" if row.attempt >= row.max_attempts else "queued"
            row.available_at = now
            row.lease_owner = None
            row.lease_expires_at = None
            row.heartbeat_at = None
            row.last_error = "worker lease expired"
            row.updated_at = now
            self._event(
                session,
                _job(row),
                "lease_expired",
                {"requeued": row.status == "queued"},
            )
        return len(rows)
