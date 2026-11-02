from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.project_delivery import (
    ApprovalDecision,
    DeliveryEnvironment,
    DeploymentStatus,
)


class RegistryBindingWrite(BaseModel):
    component_id: UUID
    pipeline_id: UUID
    azure_connection_id: UUID
    subscription_id: str = Field(min_length=1, max_length=64)
    resource_group: str = Field(min_length=1, max_length=255)
    registry_resource_id: str = Field(min_length=1, max_length=1024)
    login_server: str = Field(min_length=1, max_length=255, pattern=r"^\S+$")
    image_repository: str = Field(
        min_length=1, max_length=255, pattern=r"^[a-z0-9][a-z0-9._/-]*$"
    )
    publish_mode: Literal["acr_task", "local_docker"] = "acr_task"


class RegistryBindingResponse(RegistryBindingWrite):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    project_id: UUID
    created_by_user_id: UUID | None
    created_at: datetime
    updated_at: datetime


class BundleItemWrite(BaseModel):
    component_id: UUID
    release_id: UUID


class ProjectReleaseBundleWrite(BaseModel):
    items: list[BundleItemWrite] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_components(self):
        if len({item.component_id for item in self.items}) != len(self.items):
            raise ValueError("each component may appear once")
        return self


class BundleItemResponse(BaseModel):
    component_id: UUID
    pipeline_id: UUID
    release_id: UUID
    source_commit: str
    registry_resource_id: str
    image_reference: str
    image_digest: str
    evidence: list[str]


class ProjectReleaseBundleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    project_id: UUID
    version: int
    items: list[BundleItemResponse]
    eligibility: str
    created_by_user_id: UUID
    created_at: datetime


class RuntimePolicy(BaseModel):
    cpu: float = Field(default=0.5, gt=0, le=4)
    memory: str = Field(default="1Gi", pattern=r"^[1-9][0-9]*(Mi|Gi)$")
    min_replicas: int = Field(default=1, ge=0, le=100)
    max_replicas: int = Field(default=3, ge=1, le=300)
    ingress: Literal["external", "internal", "none"] = "internal"
    target_port: int | None = Field(default=None, ge=1, le=65535)
    health_path: str | None = Field(default="/ready", pattern=r"^/[^/].*|^/$")

    @field_validator("health_path", mode="before")
    @classmethod
    def blank_health_path_uses_tcp_probe(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def replica_range(self):
        if self.max_replicas < self.min_replicas:
            raise ValueError("max_replicas must be at least min_replicas")
        if self.ingress != "none" and self.target_port is None:
            raise ValueError("target_port is required when ingress is enabled")
        return self


class MigrationMapping(BaseModel):
    database_target_id: str = Field(min_length=1, max_length=1024)
    job_resource_id: str = Field(min_length=1, max_length=1024)
    owner_component_id: UUID
    secret_reference: str = Field(min_length=1, max_length=255)
    expected_revision: str | None = Field(default=None, max_length=255)


class EnvironmentComponentBindingWrite(BaseModel):
    environment: DeliveryEnvironment
    component_id: UUID
    azure_connection_id: UUID
    subscription_id: str = Field(min_length=1, max_length=64)
    resource_group: str = Field(min_length=1, max_length=255)
    managed_environment_resource_id: str = Field(min_length=1, max_length=1024)
    container_app_resource_id: str = Field(min_length=1, max_length=1024)
    registry_resource_id: str = Field(min_length=1, max_length=1024)
    identity_resource_ids: list[str] = Field(default_factory=list)
    secret_references: list[str] = Field(default_factory=list)
    runtime: RuntimePolicy
    strategy: Literal[
        "single_revision", "blue_green", "canary", "ab"
    ] = "single_revision"
    traffic_percentage: int | None = Field(default=None, ge=1, le=99)
    traffic_steps: list[int] = Field(default_factory=list, max_length=10)
    interval_seconds: int | None = Field(default=None, ge=1, le=86400)
    experiment_duration_seconds: int | None = Field(
        default=None, ge=60, le=2592000
    )
    manual_cutover: bool = False
    migrations: list[MigrationMapping] = Field(default_factory=list)
    smoke_checks: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_strategy_traffic(self):
        if self.strategy in {"canary", "ab"} and self.traffic_percentage is None:
            self.traffic_percentage = 10 if self.strategy == "canary" else 50
        if self.strategy in {"single_revision", "blue_green"}:
            self.traffic_percentage = None
        if self.strategy == "canary":
            if not self.traffic_steps:
                self.traffic_steps = [self.traffic_percentage or 10, 25, 50, 100]
            self.traffic_steps = list(dict.fromkeys(self.traffic_steps))
            if (
                any(weight < 1 or weight > 100 for weight in self.traffic_steps)
                or self.traffic_steps != sorted(self.traffic_steps)
                or self.traffic_steps[-1] != 100
            ):
                raise ValueError(
                    "canary traffic_steps must increase from 1-100 and end at 100"
                )
            self.traffic_percentage = self.traffic_steps[0]
            self.interval_seconds = self.interval_seconds or 600
        else:
            self.traffic_steps = []
            self.interval_seconds = None
        if self.strategy == "ab":
            self.experiment_duration_seconds = (
                self.experiment_duration_seconds or 604800
            )
        else:
            self.experiment_duration_seconds = None
        self.manual_cutover = self.strategy == "blue_green"
        return self


class DependencyWrite(BaseModel):
    component_id: UUID
    depends_on_component_id: UUID


class ProjectCDConfigurationWrite(BaseModel):
    environments: list[DeliveryEnvironment] = Field(min_length=1)
    component_ids: list[UUID] = Field(min_length=1)
    bindings: list[EnvironmentComponentBindingWrite] = Field(min_length=1)
    dependencies: list[DependencyWrite] = Field(default_factory=list)
    approval_policy: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_matrix(self):
        approved_profiles = {
            (DeliveryEnvironment.DEV,),
            (
                DeliveryEnvironment.DEV,
                DeliveryEnvironment.QA,
                DeliveryEnvironment.UAT,
                DeliveryEnvironment.PROD,
            ),
            (
                DeliveryEnvironment.DEV,
                DeliveryEnvironment.QA,
                DeliveryEnvironment.PRE_PROD,
                DeliveryEnvironment.PROD,
            ),
            (
                DeliveryEnvironment.DEV,
                DeliveryEnvironment.UAT,
                DeliveryEnvironment.PROD,
            ),
            (
                DeliveryEnvironment.DEV,
                DeliveryEnvironment.PRE_PROD,
                DeliveryEnvironment.PROD,
            ),
        }
        if tuple(self.environments) not in approved_profiles:
            raise ValueError(
                "environments must match an approved canonical delivery profile"
            )
        environments, components = set(self.environments), set(self.component_ids)
        expected = {(e, c) for e in environments for c in components}
        actual = {(item.environment, item.component_id) for item in self.bindings}
        if (
            len(self.environments) != len(environments)
            or len(self.component_ids) != len(components)
            or actual != expected
            or len(self.bindings) != len(actual)
        ):
            raise ValueError(
                "bindings must contain every selected environment/component "
                "pair exactly once"
            )
        edges = {
            (item.component_id, item.depends_on_component_id)
            for item in self.dependencies
        }
        if any(a not in components or b not in components or a == b for a, b in edges):
            raise ValueError("dependencies must reference distinct selected components")
        remaining = set(components)
        while remaining:
            ready = {
                node
                for node in remaining
                if not any(a == node and b in remaining for a, b in edges)
            }
            if not ready:
                raise ValueError("component dependencies contain a cycle")
            remaining -= ready
        owners: dict[tuple[DeliveryEnvironment, str], UUID] = {}
        for binding in self.bindings:
            for migration in binding.migrations:
                if migration.owner_component_id != binding.component_id:
                    raise ValueError(
                        "migration must be declared by its owner component"
                    )
                key = (binding.environment, migration.database_target_id.casefold())
                previous = owners.setdefault(key, migration.owner_component_id)
                if previous != migration.owner_component_id:
                    raise ValueError(
                        "a shared database target must have one migration owner"
                    )
        return self


class ProjectCDConfigurationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    project_id: UUID
    version: int
    environments: list[DeliveryEnvironment]
    component_ids: list[UUID]
    bindings: list[EnvironmentComponentBindingWrite]
    dependencies: list[DependencyWrite]
    approval_policy: dict[str, object]
    created_by_user_id: UUID
    created_at: datetime


class ProjectDeploymentWrite(BaseModel):
    bundle_id: UUID
    configuration_id: UUID
    environment: DeliveryEnvironment
    component_ids: list[UUID] | None = None
    idempotency_key: str = Field(min_length=8, max_length=255)


class ProjectDeploymentRollbackWrite(BaseModel):
    component_id: UUID


class DeploymentStrategyDecisionWrite(BaseModel):
    component_id: UUID
    action: Literal["cutover_new", "select_new", "select_previous"]


class ProjectDeploymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    project_id: UUID
    bundle_id: UUID
    configuration_id: UUID
    environment: DeliveryEnvironment
    status: DeploymentStatus
    component_ids: list[UUID]
    component_records: list[dict[str, object]]
    migration_records: list[dict[str, object]]
    blockers: list[str]
    created_by_user_id: UUID
    created_at: datetime
    updated_at: datetime


class ProjectDeploymentCapabilitiesResponse(BaseModel):
    execution_available: bool
    execution_mode: Literal["SIMULATION", "REAL", "BLOCKED"]
    supported_strategies: list[str]
    migration_jobs_available: bool
    rollback_available: bool
    reason: str | None = None


class ProjectDeploymentPlanResponse(BaseModel):
    deployment_id: UUID
    environment: DeliveryEnvironment
    component_ids: list[UUID]
    dependency_layers: list[list[UUID]]
    blockers: list[str]
    yaml: str


class ApprovalDecisionWrite(BaseModel):
    gate: Literal["pre_deploy", "qa", "uat", "pre_production", "production"]
    decision: ApprovalDecision
    reason: str = Field(default="", max_length=1000)


class ApprovalDecisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    project_id: UUID
    deployment_id: UUID
    environment: DeliveryEnvironment
    gate: str
    decision: ApprovalDecision
    digest_map: dict[str, str]
    decided_by_user_id: UUID
    reason: str
    created_at: datetime


class QAEvidenceWrite(BaseModel):
    provider: str = Field(min_length=1, max_length=100)
    external_run_id: str = Field(min_length=1, max_length=255)
    outcome: Literal["PASSED", "FAILED"]
    digest_map: dict[UUID, str] = Field(min_length=1)
    signature: str = Field(min_length=16, max_length=4096)


class QAEvidenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    project_id: UUID
    deployment_id: UUID
    provider: str
    external_run_id: str
    outcome: str
    digest_map: dict[str, str]
    signature_digest: str
    received_by_user_id: UUID
    created_at: datetime
