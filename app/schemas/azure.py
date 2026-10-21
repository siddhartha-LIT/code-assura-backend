"""Public Azure connection and discovery API contracts."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnectionStatus,
    AzureReadinessStatus,
)


class AzureConnectionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    tenant_id: str = Field(min_length=1, max_length=64)
    client_id: str | None = Field(default=None, max_length=64)
    authentication_method: AzureAuthenticationMethod
    default_subscription_id: str | None = Field(default=None, max_length=64)


class AzureConnectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
    tenant_id: str
    client_id: str | None
    authentication_method: AzureAuthenticationMethod
    default_subscription_id: str | None
    status: AzureConnectionStatus
    last_validated_at: datetime | None
    last_error_code: str | None
    last_error_message: str | None
    created_at: datetime
    updated_at: datetime


class AzureResourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    resource_type: str
    location: str | None
    resource_group: str | None
    subscription_id: str | None
    properties: dict[str, str | bool | int | None]


class AzureValidationResponse(BaseModel):
    connection: AzureConnectionResponse
    valid: bool
    subscriptions: list[AzureResourceResponse]


class AzureRunnerBindingWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: UUID
    subscription_id: str = Field(min_length=1, max_length=64)
    resource_group_name: str = Field(min_length=1, max_length=90)
    container_apps_environment_resource_id: str = Field(min_length=1, max_length=1024)
    container_apps_job_resource_id: str = Field(min_length=1, max_length=1024)
    acr_registry_resource_id: str = Field(min_length=1, max_length=1024)
    acr_task_resource_id: str = Field(min_length=1, max_length=1024)
    blob_container_resource_id: str = Field(min_length=1, max_length=1024)
    control_plane_identity_resource_id: str = Field(min_length=1, max_length=1024)
    workload_identity_resource_id: str = Field(min_length=1, max_length=1024)
    runner_image: str = Field(min_length=1, max_length=1024)
    cpu_millis: int = Field(ge=250, le=4000)
    memory_mib: int = Field(ge=256, le=8192)
    timeout_seconds: int = Field(ge=60, le=3600)
    allowed_resource_ids: list[str] = Field(min_length=7, max_length=7)


class AzureRunnerBindingResponse(AzureRunnerBindingWrite):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    execution_enabled: bool
    created_at: datetime
    updated_at: datetime


class AzureReadinessCheckResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    status: AzureReadinessStatus
    detail: str


class AzureRunnerReadinessResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    binding_id: UUID
    organization_id: UUID
    status: AzureReadinessStatus
    execution_enabled: bool
    checked_at: datetime
    checks: list[AzureReadinessCheckResponse]
