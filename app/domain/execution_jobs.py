from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.common.errors import DomainValidationError


class ExecutionJobStatus(StrEnum):
    QUEUED = "queued"
    LEASED = "leased"
    RETRY_WAIT = "retry_wait"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


TERMINAL_JOB_STATUSES = frozenset(
    {
        ExecutionJobStatus.CANCELLED,
        ExecutionJobStatus.SUCCEEDED,
        ExecutionJobStatus.FAILED,
    }
)


@dataclass(frozen=True, slots=True)
class ExecutionJob:
    organization_id: UUID
    run_id: UUID
    status: ExecutionJobStatus = ExecutionJobStatus.QUEUED
    attempt: int = 0
    max_attempts: int = 3
    available_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    heartbeat_at: datetime | None = None
    cancellation_requested_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise DomainValidationError("execution job max_attempts must be positive")
        if self.attempt < 0 or self.attempt > self.max_attempts:
            raise DomainValidationError("execution job attempt is invalid")
        leased = self.status in {
            ExecutionJobStatus.LEASED,
            ExecutionJobStatus.CANCEL_REQUESTED,
        }
        if leased and (not self.lease_owner or self.lease_expires_at is None):
            raise DomainValidationError("leased execution jobs require lease metadata")

    def request_cancellation(self, now: datetime) -> "ExecutionJob":
        if self.status in TERMINAL_JOB_STATUSES:
            return self
        if self.status in {ExecutionJobStatus.QUEUED, ExecutionJobStatus.RETRY_WAIT}:
            return replace(
                self,
                status=ExecutionJobStatus.CANCELLED,
                cancellation_requested_at=now,
                updated_at=now,
            )
        return replace(
            self,
            status=ExecutionJobStatus.CANCEL_REQUESTED,
            cancellation_requested_at=now,
            updated_at=now,
        )


@dataclass(frozen=True, slots=True)
class ExecutionEvent:
    organization_id: UUID
    job_id: UUID
    run_id: UUID
    event_type: str
    sanitized_payload: dict[str, object] = field(default_factory=dict)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: UUID = field(default_factory=uuid4)


@dataclass(frozen=True, slots=True)
class RunnerExecutionRequest:
    organization_id: UUID
    project_id: UUID
    pipeline_id: UUID
    run_id: UUID
    configuration_version_id: UUID
    source_commit: str | None
    repository_id: UUID | None
    allowed_resources: tuple[str, ...] = ()
    approved_secret_references: tuple[str, ...] = ()
    execution_limits: tuple[tuple[str, int], ...] = ()
