import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.common.errors import DomainValidationError

_DIGEST = re.compile(r"[0-9a-f]{64}")


class ReleaseStatus(StrEnum):
    READY = "ready"
    REVOKED = "revoked"


class ReleaseArtifactKind(StrEnum):
    IMAGE = "image"
    BUILD_RESULT = "build_result"
    TEST_RESULT = "test_result"
    SECURITY_RESULT = "security_result"


@dataclass(frozen=True, slots=True)
class ReleaseArtifact:
    release_id: UUID
    kind: ReleaseArtifactKind
    reference: str
    digest_algorithm: str | None = None
    digest: str | None = None
    sanitized_metadata: dict[str, object] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        if not self.reference.strip():
            raise DomainValidationError("release artifact reference is required")
        if self.digest is not None and not _DIGEST.fullmatch(self.digest):
            raise DomainValidationError("release artifact digest must be SHA256 hex")


@dataclass(frozen=True, slots=True)
class Release:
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
    artifacts: tuple[ReleaseArtifact, ...]
    created_by_user_id: UUID
    idempotency_key_hash: str
    status: ReleaseStatus = ReleaseStatus.READY
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        if not self.source_commit.strip():
            raise DomainValidationError("release source commit is required")
        if not _DIGEST.fullmatch(self.image_digest):
            raise DomainValidationError("release image digest must be SHA256 hex")
        if not self.image_reference.endswith(f"@sha256:{self.image_digest}"):
            raise DomainValidationError("release image reference must be digest pinned")
        if not self.registry_resource_id.strip():
            raise DomainValidationError("release registry resource is required")
        if not self.idempotency_key_hash:
            raise DomainValidationError("release idempotency identity is required")
        if not self.artifacts or not any(
            item.kind is ReleaseArtifactKind.IMAGE for item in self.artifacts
        ):
            raise DomainValidationError(
                "release must contain an immutable image artifact"
            )
        if any(item.release_id != self.id for item in self.artifacts):
            raise DomainValidationError("release artifact belongs to another release")
