"""Organization-owned Microsoft Azure connection records."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.common.errors import DomainValidationError


class AzureAuthenticationMethod(StrEnum):
    MANAGED_IDENTITY = "managed_identity"
    WORKLOAD_IDENTITY = "workload_identity"
    AZURE_CLI = "azure_cli"


class AzureConnectionStatus(StrEnum):
    UNVALIDATED = "unvalidated"
    CONNECTED = "connected"
    ERROR = "error"


class AzureReadinessStatus(StrEnum):
    CONFIGURED = "configured"
    READ_ONLY_VERIFIED = "read_only_verified"
    NOT_VERIFIED = "not_verified"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class AzureConnection:
    organization_id: UUID
    name: str
    tenant_id: str
    authentication_method: AzureAuthenticationMethod
    client_id: str | None = None
    default_subscription_id: str | None = None
    id: UUID = field(default_factory=uuid4)
    status: AzureConnectionStatus = AzureConnectionStatus.UNVALIDATED
    last_validated_at: datetime | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    created_by_user_id: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        name = self.name.strip()
        tenant_id = self.tenant_id.strip()
        client_id = self.client_id.strip() if self.client_id else None
        subscription_id = (
            self.default_subscription_id.strip()
            if self.default_subscription_id
            else None
        )
        if not name:
            raise DomainValidationError("Azure connection name is required")
        if not tenant_id:
            raise DomainValidationError("Azure tenant ID is required")
        if self.authentication_method in {
            AzureAuthenticationMethod.MANAGED_IDENTITY,
            AzureAuthenticationMethod.WORKLOAD_IDENTITY,
        } and not client_id:
            raise DomainValidationError(
                "A client ID is required for the selected Azure authentication method"
            )
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "tenant_id", tenant_id)
        object.__setattr__(self, "client_id", client_id)
        object.__setattr__(self, "default_subscription_id", subscription_id)

    def mark_connected(self, *, validated_at: datetime) -> "AzureConnection":
        return replace(
            self,
            status=AzureConnectionStatus.CONNECTED,
            last_validated_at=validated_at,
            last_error_code=None,
            last_error_message=None,
            updated_at=validated_at,
        )

    def mark_error(
        self, *, code: str, message: str, validated_at: datetime
    ) -> "AzureConnection":
        return replace(
            self,
            status=AzureConnectionStatus.ERROR,
            last_validated_at=validated_at,
            last_error_code=code,
            last_error_message=message,
            updated_at=validated_at,
        )


@dataclass(frozen=True, slots=True)
class AzureResource:
    id: str
    name: str
    resource_type: str
    location: str | None = None
    resource_group: str | None = None
    subscription_id: str | None = None
    properties: dict[str, str | bool | int | None] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AzureValidationResult:
    connection: AzureConnection
    valid: bool
    subscriptions: tuple[AzureResource, ...] = ()


@dataclass(frozen=True, slots=True)
class AzureRunnerBinding:
    """Organization-owned allowlist for one isolated Azure runner boundary."""

    organization_id: UUID
    connection_id: UUID
    subscription_id: str
    resource_group_name: str
    container_apps_environment_resource_id: str
    container_apps_job_resource_id: str
    acr_registry_resource_id: str
    acr_task_resource_id: str
    blob_container_resource_id: str
    control_plane_identity_resource_id: str
    workload_identity_resource_id: str
    runner_image: str
    cpu_millis: int
    memory_mib: int
    timeout_seconds: int
    allowed_resource_ids: tuple[str, ...]
    id: UUID = field(default_factory=uuid4)
    execution_enabled: bool = False
    created_by_user_id: UUID | None = None
    updated_by_user_id: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        text_fields = (
            "subscription_id",
            "resource_group_name",
            "container_apps_environment_resource_id",
            "container_apps_job_resource_id",
            "acr_registry_resource_id",
            "acr_task_resource_id",
            "blob_container_resource_id",
            "control_plane_identity_resource_id",
            "workload_identity_resource_id",
            "runner_image",
        )
        for name in text_fields:
            value = getattr(self, name).strip()
            if not value:
                raise DomainValidationError(f"Azure runner {name} is required")
            object.__setattr__(self, name, value)
        if self.execution_enabled:
            raise DomainValidationError(
                "Azure runner execution cannot be enabled by resource binding"
            )
        if not (250 <= self.cpu_millis <= 4000):
            raise DomainValidationError("runner CPU limit is outside the allowed range")
        if not (256 <= self.memory_mib <= 8192):
            raise DomainValidationError(
                "runner memory limit is outside the allowed range"
            )
        if not (60 <= self.timeout_seconds <= 3600):
            raise DomainValidationError("runner timeout is outside the allowed range")
        if "@sha256:" not in self.runner_image.casefold():
            raise DomainValidationError("runner image must be pinned by digest")
        allowlist = tuple(
            dict.fromkeys(item.strip() for item in self.allowed_resource_ids)
        )
        if not allowlist or any(not item for item in allowlist):
            raise DomainValidationError("Azure runner resource allowlist is required")
        object.__setattr__(self, "allowed_resource_ids", allowlist)

    @property
    def required_resource_ids(self) -> tuple[str, ...]:
        return (
            self.container_apps_environment_resource_id,
            self.container_apps_job_resource_id,
            self.acr_registry_resource_id,
            self.acr_task_resource_id,
            self.blob_container_resource_id,
            self.control_plane_identity_resource_id,
            self.workload_identity_resource_id,
        )


@dataclass(frozen=True, slots=True)
class AzureReadinessCheck:
    name: str
    status: AzureReadinessStatus
    detail: str


@dataclass(frozen=True, slots=True)
class AzureRunnerReadiness:
    binding_id: UUID
    organization_id: UUID
    status: AzureReadinessStatus
    execution_enabled: bool
    checked_at: datetime
    checks: tuple[AzureReadinessCheck, ...]
