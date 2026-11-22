from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl


class PerformanceConfigurationWrite(BaseModel):
    environment: Literal["UAT", "PRE-PROD"]
    engine: Literal["k6"] = "k6"
    test_type: Literal[
        "Load", "Stress", "Spike", "Endurance", "Scalability", "API response time"
    ]
    target_url: HttpUrl
    script_path: str | None = Field(default=None, max_length=1024)
    virtual_users: int = Field(ge=1, le=500)
    request_rate: int = Field(ge=1, le=250)
    ramp_up_seconds: int = Field(ge=0, le=3600)
    duration_seconds: int = Field(ge=10, le=14400)
    p95_ms: int = Field(gt=0, le=120000)
    p99_ms: int = Field(gt=0, le=120000)
    max_error_rate: float = Field(ge=0, le=1)
    min_throughput: float = Field(ge=0, le=250)
    blocking: bool = True
    approval_required: bool = True


class PerformanceConfigurationResponse(BaseModel):
    id: UUID
    project_id: UUID
    version: int
    environment: str
    engine: str
    test_type: str
    target_url: str
    script_path: str | None
    workload: dict
    thresholds: dict
    blocking: bool
    approval_required: bool
    created_at: datetime


class PerformanceExecutionResponse(BaseModel):
    id: UUID
    project_id: UUID
    configuration_id: UUID
    release_bundle_id: UUID | None
    component_id: UUID | None
    environment: str | None
    artifact_digest: str | None
    status: str
    metrics: dict
    threshold_results: list[dict]
    stdout: str
    stderr: str
    failure_reason: str | None
    promotion_blocked: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class PerformanceExecutionWrite(BaseModel):
    release_bundle_id: UUID
    component_id: UUID
    environment: str = Field(min_length=1, max_length=64)
    artifact_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
