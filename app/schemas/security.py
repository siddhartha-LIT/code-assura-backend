from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class SecurityFindingResponse(BaseModel):
    id: UUID
    title: str
    rule: str
    severity: str
    scanner: str
    project: str
    project_id: UUID
    source_location: str
    vulnerability_id: str | None
    description: str
    recommended_action: str
    detected_at: datetime
    status: str
    assigned_to: str | None
    acknowledged_at: datetime | None
    exception_reason: str | None
    exception_expires_at: datetime | None


class SecurityFindingWorkflowWrite(BaseModel):
    action: str
    assignee: str | None = None
    reason: str | None = None
    expires_at: datetime | None = None


class SecurityScannerRunResponse(BaseModel):
    id: UUID
    scanner: str
    project: str
    project_id: UUID
    status: str
    findings: int
    executed_at: datetime
    duration_seconds: int


class SecurityGateResponse(BaseModel):
    id: str
    project: str
    project_id: UUID
    gate: str
    status: str
    reason: str
    evaluated_at: datetime


class SecurityEvidenceResponse(BaseModel):
    id: str
    title: str
    category: str
    project: str
    project_id: UUID
    source: str
    run_id: UUID
    commit_sha: str | None
    image_digest: str | None
    framework_controls: dict[str, list[str]]
    captured_at: datetime
    status: str


class ComplianceCoverageResponse(BaseModel):
    framework: str
    evidenced_controls: int
    applicable_controls: int
    coverage_percent: int
    controls: list[str]
    statement: str


class SecurityAuditEventResponse(BaseModel):
    id: str
    action: str
    actor: str
    project: str
    project_id: UUID
    detail: str
    occurred_at: datetime
    tone: str


class SecuritySnapshotResponse(BaseModel):
    generated_at: datetime
    active_runs: int
    findings_total: int
    scanner_runs_total: int
    gates_total: int
    audit_events_total: int
    offset: int
    limit: int
    findings: list[SecurityFindingResponse]
    scanner_runs: list[SecurityScannerRunResponse]
    gates: list[SecurityGateResponse]
    evidence: list[SecurityEvidenceResponse]
    compliance_coverage: list[ComplianceCoverageResponse]
    audit_events: list[SecurityAuditEventResponse]
