"""Project-scoped multi-component release and delivery records."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.common.errors import DomainValidationError


class DeliveryEnvironment(StrEnum):
    DEV = "dev"
    QA = "qa"
    UAT = "uat"
    PRE_PROD = "pre_prod"
    PROD = "prod"


class DeploymentStatus(StrEnum):
    PENDING = "PENDING"
    BLOCKED = "BLOCKED"
    RUNNING = "RUNNING"
    PARTIALLY_DEPLOYED = "PARTIALLY_DEPLOYED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    ROLLBACK_REQUIRED = "ROLLBACK_REQUIRED"
    SIMULATED = "SIMULATED"


class ApprovalDecision(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


@dataclass(frozen=True, slots=True)
class RegistryBinding:
    organization_id: UUID
    project_id: UUID
    component_id: UUID
    pipeline_id: UUID
    azure_connection_id: UUID
    subscription_id: str
    resource_group: str
    registry_resource_id: str
    login_server: str
    image_repository: str
    publish_mode: str = "acr_task"
    id: UUID = field(default_factory=uuid4)
    created_by_user_id: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        for name in (
            "subscription_id",
            "resource_group",
            "registry_resource_id",
            "login_server",
            "image_repository",
        ):
            value = str(getattr(self, name)).strip()
            if not value or any(
                character.isspace()
                for character in value
                if name in {"login_server", "image_repository"}
            ):
                raise DomainValidationError(f"{name} is invalid")
            object.__setattr__(self, name, value)
        if self.publish_mode not in {"acr_task", "local_docker"}:
            raise DomainValidationError("unsupported registry publish mode")


@dataclass(frozen=True, slots=True)
class BundleItem:
    component_id: UUID
    pipeline_id: UUID
    release_id: UUID
    source_commit: str
    registry_resource_id: str
    image_reference: str
    image_digest: str
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProjectReleaseBundle:
    organization_id: UUID
    project_id: UUID
    version: int
    items: tuple[BundleItem, ...]
    eligibility: str
    created_by_user_id: UUID
    id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if self.version < 1 or not self.items:
            raise DomainValidationError("bundle version and items are required")
        component_ids = [item.component_id for item in self.items]
        if len(component_ids) != len(set(component_ids)):
            raise DomainValidationError(
                "a bundle can contain one release per component"
            )


@dataclass(frozen=True, slots=True)
class ProjectCDConfiguration:
    organization_id: UUID
    project_id: UUID
    version: int
    environments: tuple[DeliveryEnvironment, ...]
    component_ids: tuple[UUID, ...]
    bindings: tuple[dict[str, object], ...]
    dependencies: tuple[dict[str, object], ...]
    approval_policy: dict[str, object]
    created_by_user_id: UUID
    id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if self.version < 1 or not self.environments or not self.component_ids:
            raise DomainValidationError("configuration scope is required")
        if len(self.component_ids) != len(set(self.component_ids)):
            raise DomainValidationError("component IDs must be unique")
        expected = {
            (environment.value, str(component_id))
            for environment in self.environments
            for component_id in self.component_ids
        }
        actual = {
            (str(item.get("environment")), str(item.get("component_id")))
            for item in self.bindings
        }
        if actual != expected:
            raise DomainValidationError(
                "every selected environment/component pair needs exactly one binding"
            )


@dataclass(frozen=True, slots=True)
class ProjectDeployment:
    organization_id: UUID
    project_id: UUID
    bundle_id: UUID
    configuration_id: UUID
    environment: DeliveryEnvironment
    status: DeploymentStatus
    component_ids: tuple[UUID, ...]
    component_records: tuple[dict[str, object], ...]
    migration_records: tuple[dict[str, object], ...]
    blockers: tuple[str, ...]
    idempotency_key_hash: str
    created_by_user_id: UUID
    id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, slots=True)
class DeploymentApproval:
    organization_id: UUID
    project_id: UUID
    deployment_id: UUID
    environment: DeliveryEnvironment
    gate: str
    decision: ApprovalDecision
    digest_map: dict[str, str]
    decided_by_user_id: UUID
    reason: str = ""
    id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, slots=True)
class QAEvidence:
    organization_id: UUID
    project_id: UUID
    deployment_id: UUID
    provider: str
    external_run_id: str
    outcome: str
    digest_map: dict[str, str]
    signature_digest: str
    received_by_user_id: UUID
    id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
