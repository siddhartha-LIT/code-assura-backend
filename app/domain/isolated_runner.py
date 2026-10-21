"""Versioned, secret-free contract between the control plane and isolated runners."""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.common.errors import DomainValidationError

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


class RunnerCapability(StrEnum):
    TEST = "test"
    VALIDATE = "validate"
    SECURITY_SCAN = "security_scan"
    IMAGE_BUILD = "image_build"


class IsolatedJobState(StrEnum):
    SUBMITTED = "submitted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


TERMINAL_ISOLATED_STATES = frozenset(
    {
        IsolatedJobState.SUCCEEDED,
        IsolatedJobState.FAILED,
        IsolatedJobState.CANCELLED,
        IsolatedJobState.TIMED_OUT,
    }
)


@dataclass(frozen=True, slots=True)
class RunnerLimits:
    cpu_millis: int
    memory_mib: int
    timeout_seconds: int

    def __post_init__(self) -> None:
        if not 100 <= self.cpu_millis <= 8000:
            raise DomainValidationError("runner CPU limit is outside the allowed range")
        if not 128 <= self.memory_mib <= 32768:
            raise DomainValidationError(
                "runner memory limit is outside the allowed range"
            )
        if not 1 <= self.timeout_seconds <= 7200:
            raise DomainValidationError("runner timeout is outside the allowed range")


@dataclass(frozen=True, slots=True)
class ArtifactReference:
    uri: str
    sha256: str

    def __post_init__(self) -> None:
        if not self.uri.strip() or not _SHA256.fullmatch(self.sha256):
            raise DomainValidationError("artifact reference requires a URI and SHA-256")


@dataclass(frozen=True, slots=True)
class IsolatedJobRequest:
    organization_id: UUID
    project_id: UUID
    pipeline_id: UUID
    run_id: UUID
    configuration_version_id: UUID
    source_commit: str
    action_id: str
    action_definition_sha256: str
    capabilities: frozenset[RunnerCapability]
    limits: RunnerLimits
    lease_fence: int
    idempotency_key: str
    correlation_id: UUID = field(default_factory=uuid4)
    scoped_credential_references: tuple[str, ...] = ()
    inputs: tuple[ArtifactReference, ...] = ()
    contract_version: str = "1.0"

    def __post_init__(self) -> None:
        if self.contract_version != "1.0":
            raise DomainValidationError("unsupported isolated runner contract version")
        if not _COMMIT.fullmatch(self.source_commit):
            raise DomainValidationError("source commit must be a full hexadecimal SHA")
        if not _SHA256.fullmatch(self.action_definition_sha256):
            raise DomainValidationError("action definition requires a SHA-256")
        if not self.action_id.strip() or not self.capabilities:
            raise DomainValidationError("runner action and capabilities are required")
        if self.lease_fence < 1 or not self.idempotency_key.strip():
            raise DomainValidationError("runner fencing and idempotency are required")
        if any(
            not item.strip() or "=" in item
            for item in self.scoped_credential_references
        ):
            raise DomainValidationError(
                "credential references must contain names, not values"
            )


@dataclass(frozen=True, slots=True)
class IsolatedJobHandle:
    provider: str
    external_id: str
    organization_id: UUID
    run_id: UUID
    lease_fence: int
    idempotency_key: str


@dataclass(frozen=True, slots=True)
class IsolatedJobResult:
    state: IsolatedJobState
    exit_code: int | None = None
    artifacts: tuple[ArtifactReference, ...] = ()
    error_code: str | None = None
