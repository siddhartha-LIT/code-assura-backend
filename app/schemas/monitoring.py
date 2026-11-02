"""Read-only, tenant-scoped monitoring query contracts."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class MonitoringWindow(BaseModel):
    start: datetime
    end: datetime


class MonitoringAvailability(BaseModel):
    state: Literal["AVAILABLE", "PARTIAL", "UNAVAILABLE"]
    reason: str | None = None
    source: str | None = None
    observed_at: datetime | None = None
    fresh_until: datetime | None = None


class MonitoringMetricSample(BaseModel):
    value: float
    unit: str
    observed_at: datetime
    source: str


class MonitoringResourceObservation(BaseModel):
    resource_id: str
    resource_type: Literal["container_app", "container_app_job"]
    state: str
    availability: MonitoringAvailability


class MonitoringHealthEvidence(BaseModel):
    outcome: Literal["HEALTHY", "UNHEALTHY", "NOT_VERIFIED"]
    source: str
    observed_at: datetime
    deployment_id: UUID
    revision: str | None = None


class MonitoringServiceHealth(BaseModel):
    organization_id: UUID
    project_id: UUID
    environment: str
    component_id: UUID
    container_app_resource_id: str
    managed_environment_resource_id: str
    current_health: Literal["HEALTHY", "UNHEALTHY", "DEGRADED", "UNKNOWN"] = (
        "UNKNOWN"
    )
    current_health_reason: str = (
        "Continuous runtime telemetry is not configured for this service"
    )
    telemetry: MonitoringAvailability
    last_deployment_id: UUID | None = None
    last_deployment_status: str | None = None
    last_deployment_observed_at: datetime | None = None
    last_health_observation: MonitoringHealthEvidence | None = None
    active_revision: str | None = None
    metrics: dict[str, MonitoringMetricSample] = Field(default_factory=dict)
    related_jobs: list[MonitoringResourceObservation] = Field(default_factory=list)


class MonitoringServicePage(BaseModel):
    items: list[MonitoringServiceHealth]
    offset: int = Field(ge=0)
    limit: int = Field(ge=1)
    total: int = Field(ge=0)
    window: MonitoringWindow
    availability: MonitoringAvailability


class MonitoringOverview(BaseModel):
    organization_id: UUID
    project_id: UUID
    project_name: str
    window: MonitoringWindow
    availability: MonitoringAvailability
    environments: list[str]
    component_ids: list[UUID]
    configured_services: int = Field(ge=0)
    deployments_observed: int = Field(ge=0)
    health_observations: int = Field(ge=0)
    current_healthy_services: int | None = Field(default=None, ge=0)


class MonitoringLogEntry(BaseModel):
    timestamp: datetime
    message: str
    service: str | None = None
    environment: str | None = None
    component_id: UUID | None = None
    pipeline_id: UUID | None = None
    run_id: UUID | None = None
    step_id: str | None = None
    stream: str | None = None
    severity: str | None = None
    correlation_id: str | None = None
    trace_id: str | None = None
    span_id: str | None = None


class MonitoringLogPage(BaseModel):
    items: list[MonitoringLogEntry]
    limit: int = Field(ge=1, le=100)
    next_cursor: int | None = Field(default=None, ge=0)
    window: MonitoringWindow
    availability: MonitoringAvailability

