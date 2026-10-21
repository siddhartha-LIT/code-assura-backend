from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.deployments import DeploymentEnvironment, DeploymentStrategyKind


class DeploymentTargetWrite(BaseModel):
    azure_connection_id: UUID
    subscription_id: str = Field(min_length=1, max_length=64)
    resource_group: str = Field(min_length=1, max_length=255)
    acr_resource_id: str = Field(min_length=1, max_length=1024)
    container_app_environment_resource_id: str = Field(min_length=1, max_length=1024)
    container_app_resource_id: str = Field(min_length=1, max_length=1024)
    environment: DeploymentEnvironment = DeploymentEnvironment.DEV


class DeploymentTargetResponse(DeploymentTargetWrite):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    project_id: UUID
    pipeline_id: UUID
    created_by_user_id: UUID | None
    validated_at: datetime
    created_at: datetime
    updated_at: datetime


class MigrationPolicyWrite(BaseModel):
    enabled: bool = False
    tool: Literal["alembic", "flyway", "liquibase"] = "alembic"
    operation: Literal["upgrade_head", "migrate"] = "upgrade_head"
    secret_reference: str | None = Field(default=None, max_length=255)
    timeout_seconds: int = Field(default=900, ge=30, le=3600)
    verify_schema: bool = True

    @model_validator(mode="after")
    def require_secret_reference(self):
        if self.enabled and not (self.secret_reference or "").strip():
            raise ValueError(
                "An environment database secret reference is required when "
                "migrations are enabled"
            )
        return self


class HealthPolicyWrite(BaseModel):
    required: bool = True
    path: str = Field(default="/ready", min_length=1, max_length=255)
    timeout_seconds: int = Field(default=60, ge=5, le=600)

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        if not value.startswith("/") or value.startswith("//"):
            raise ValueError("Health path must be an application-relative path")
        return value


class ApprovalPolicyWrite(BaseModel):
    required_before_deploy: bool = False
    required_before_promotion: bool = True


class CDConfigurationWrite(BaseModel):
    deployment_target_id: UUID
    environment: DeploymentEnvironment = DeploymentEnvironment.DEV
    strategy_key: DeploymentStrategyKind = DeploymentStrategyKind.SINGLE_REVISION
    strategy_version: int = Field(default=1, ge=1)
    release_digest: str | None = Field(default=None, max_length=1024)
    migration_policy: MigrationPolicyWrite | None = None
    health_policy: HealthPolicyWrite = Field(default_factory=HealthPolicyWrite)
    approval_policy: ApprovalPolicyWrite = Field(default_factory=ApprovalPolicyWrite)


class CDConfigurationResponse(CDConfigurationWrite):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    pipeline_id: UUID
    version: int
    created_by_user_id: UUID | None
    created_at: datetime


class DeploymentStrategyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    key: DeploymentStrategyKind
    version: int
    display_name: str
    provider: str
    environments: tuple[DeploymentEnvironment, ...]
    execution_available: bool
    description: str
