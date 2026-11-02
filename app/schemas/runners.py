from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.runner_readiness import RunnerProvider


class WorkerHeartbeatRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=255)
    capabilities: tuple[str, ...] = Field(max_length=20)
    blockers: tuple[str, ...] = Field(default=(), max_length=20)


class RunnerReadinessResponse(BaseModel):
    provider: RunnerProvider
    ready: bool
    capabilities: tuple[str, ...]
    blockers: tuple[str, ...]
    worker_id: str | None
    heartbeat_at: datetime | None
    expires_at: datetime | None
    checked_at: datetime
