from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.execution_jobs import ExecutionJobStatus
from app.domain.releases import ReleaseArtifactKind, ReleaseStatus


class ReleaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deployment_target_id: UUID


class ReleaseArtifactResponse(BaseModel):
    id: UUID
    kind: ReleaseArtifactKind
    reference: str
    digest_algorithm: str | None
    digest: str | None
    sanitized_metadata: dict[str, object]
    created_at: datetime


class ReleaseResponse(BaseModel):
    id: UUID
    organization_id: UUID
    project_id: UUID
    pipeline_id: UUID
    run_id: UUID
    pipeline_config_version_id: UUID
    repository_id: UUID
    source_commit: str
    deployment_target_id: UUID
    azure_connection_id: UUID
    registry_resource_id: str
    image_reference: str
    image_digest: str
    status: ReleaseStatus
    created_by_user_id: UUID
    created_at: datetime
    artifacts: list[ReleaseArtifactResponse]


class ReleaseHandoffResponse(BaseModel):
    release: ReleaseResponse
    cd_configuration_id: UUID
    deployment_target_id: UUID
    azure_connection_id: UUID
    strategy_key: str
    environment: str


class ExecutionJobResponse(BaseModel):
    id: UUID
    organization_id: UUID
    run_id: UUID
    status: ExecutionJobStatus
    attempt: int
    max_attempts: int
    available_at: datetime
    lease_expires_at: datetime | None
    cancellation_requested_at: datetime | None
    created_at: datetime
    updated_at: datetime
    last_error: str | None = Field(default=None, description="Sanitized worker error")
