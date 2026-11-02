from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class RunnerProvider(StrEnum):
    DISABLED = "DISABLED"
    LOCAL_DOCKER = "LOCAL_DOCKER"
    AZURE = "AZURE"


LOCAL_DOCKER_BASE_CAPABILITIES = (
    "SOURCE",
    "VALIDATE",
    "PREPARE",
    "TEST",
    "SECURITY",
)

LOCAL_DOCKER_CAPABILITIES = (
    *LOCAL_DOCKER_BASE_CAPABILITIES,
    "BUILD_ARTIFACT",
    "PUBLISH",
)

VALIDATION_ONLY_CAPABILITIES = frozenset(LOCAL_DOCKER_BASE_CAPABILITIES)
FULL_CI_CAPABILITIES = frozenset(LOCAL_DOCKER_CAPABILITIES)


@dataclass(frozen=True, slots=True)
class RunnerRegistration:
    organization_id: UUID
    worker_id: str
    provider: RunnerProvider
    capabilities: tuple[str, ...]
    blockers: tuple[str, ...]
    heartbeat_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class RunnerReadiness:
    provider: RunnerProvider
    ready: bool
    capabilities: tuple[str, ...]
    blockers: tuple[str, ...]
    worker_id: str | None
    heartbeat_at: datetime | None
    expires_at: datetime | None
    checked_at: datetime
