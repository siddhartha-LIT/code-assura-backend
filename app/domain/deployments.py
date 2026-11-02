"""Backend-authoritative continuous-delivery configuration contracts."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.common.errors import DomainValidationError


class DeploymentEnvironment(StrEnum):
    DEV = "dev"


class DeploymentStrategyKind(StrEnum):
    SINGLE_REVISION = "single_revision"
    BLUE_GREEN = "blue_green"
    CANARY = "canary"
    AB = "ab"


@dataclass(frozen=True, slots=True)
class DeploymentStrategyDefinition:
    key: DeploymentStrategyKind
    version: int
    display_name: str
    provider: str
    environments: tuple[DeploymentEnvironment, ...]
    execution_available: bool
    description: str


STRATEGIES = (
    DeploymentStrategyDefinition(
        DeploymentStrategyKind.SINGLE_REVISION,
        1,
        "Single revision",
        "azure_container_apps",
        (DeploymentEnvironment.DEV,),
        True,
        "Replace the active Container Apps revision with one immutable image digest.",
    ),
    DeploymentStrategyDefinition(
        DeploymentStrategyKind.BLUE_GREEN,
        1,
        "Blue/Green",
        "azure_container_apps",
        (DeploymentEnvironment.DEV,),
        False,
        "Versioned definition only; traffic cutover execution is not implemented.",
    ),
    DeploymentStrategyDefinition(
        DeploymentStrategyKind.CANARY,
        1,
        "Canary",
        "azure_container_apps",
        (DeploymentEnvironment.DEV,),
        False,
        "Versioned definition only; progressive traffic execution is not implemented.",
    ),
    DeploymentStrategyDefinition(
        DeploymentStrategyKind.AB,
        1,
        "A/B traffic split",
        "azure_container_apps",
        (DeploymentEnvironment.DEV,),
        False,
        "Versioned definition only; weighted traffic execution uses project delivery.",
    ),
)


def strategy_definition(
    key: DeploymentStrategyKind, version: int
) -> DeploymentStrategyDefinition:
    for definition in STRATEGIES:
        if definition.key is key and definition.version == version:
            return definition
    raise DomainValidationError("Unsupported deployment strategy version")


@dataclass(frozen=True, slots=True)
class DeploymentTarget:
    organization_id: UUID
    project_id: UUID
    pipeline_id: UUID
    azure_connection_id: UUID
    subscription_id: str
    resource_group: str
    acr_resource_id: str
    container_app_environment_resource_id: str
    container_app_resource_id: str
    environment: DeploymentEnvironment = DeploymentEnvironment.DEV
    id: UUID = field(default_factory=uuid4)
    created_by_user_id: UUID | None = None
    validated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        for name in (
            "subscription_id",
            "resource_group",
            "acr_resource_id",
            "container_app_environment_resource_id",
            "container_app_resource_id",
        ):
            value = str(getattr(self, name)).strip()
            if not value:
                raise DomainValidationError(f"{name} is required")
            object.__setattr__(self, name, value)


_DIGEST = re.compile(r"^[^\s@]+@sha256:[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class CDConfiguration:
    organization_id: UUID
    pipeline_id: UUID
    deployment_target_id: UUID
    environment: DeploymentEnvironment
    version: int
    strategy_key: DeploymentStrategyKind
    strategy_version: int
    health_policy: dict[str, object]
    approval_policy: dict[str, object]
    migration_policy: dict[str, object] | None = None
    release_digest: str | None = None
    id: UUID = field(default_factory=uuid4)
    created_by_user_id: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if self.version < 1 or self.strategy_version < 1:
            raise DomainValidationError("Configuration versions must be positive")
        strategy_definition(self.strategy_key, self.strategy_version)
        if self.release_digest and not _DIGEST.fullmatch(self.release_digest):
            raise DomainValidationError(
                "Release reference must be an immutable sha256 image digest"
            )
