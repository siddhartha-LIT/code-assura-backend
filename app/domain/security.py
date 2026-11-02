from dataclasses import dataclass
from datetime import datetime

from app.domain.common.identifiers import EntityId


@dataclass(frozen=True, slots=True)
class SecurityFinding:
    id: EntityId
    pipeline_id: EntityId
    fingerprint: str
    scanner: str
    rule: str
    title: str
    severity: str
    source_location: str
    vulnerability_id: str | None
    description: str
    recommended_action: str
    first_seen_at: datetime
    last_seen_at: datetime
    status: str
    assigned_to: str | None = None
    acknowledged_at: datetime | None = None
    exception_reason: str | None = None
    exception_expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SecurityScanRun:
    id: EntityId
    run_id: EntityId
    pipeline_id: EntityId
    scanner: str
    step_definition_id: str
    status: str
    findings_count: int
    executed_at: datetime
    duration_seconds: int


@dataclass(frozen=True, slots=True)
class NormalizedSecurityFinding:
    fingerprint: str
    scanner: str
    rule: str
    title: str
    severity: str
    source_location: str
    vulnerability_id: str | None
    description: str
    recommended_action: str


@dataclass(frozen=True, slots=True)
class SecurityGateOutcome:
    id: EntityId
    run_id: EntityId
    pipeline_id: EntityId
    policy_version: int
    gate: str
    status: str
    reason: str
    evaluated_at: datetime


@dataclass(frozen=True, slots=True)
class SecurityFindingAuditEvent:
    id: EntityId
    finding_id: EntityId
    pipeline_id: EntityId
    action: str
    actor: str
    detail: str
    occurred_at: datetime
