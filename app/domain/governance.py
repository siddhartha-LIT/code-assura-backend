"""Provider-neutral governance policy contracts.

Rules are deliberately declarative and closed: no source code, expressions, or
attribute traversal is accepted by the evaluator.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID


class PolicyLifecycle(StrEnum):
    DRAFT = "DRAFT"
    VALIDATED = "VALIDATED"
    PUBLISHED = "PUBLISHED"
    RETIRED = "RETIRED"


class PolicyScope(StrEnum):
    ORGANIZATION = "ORGANIZATION"
    PROJECT = "PROJECT"
    ENVIRONMENT = "ENVIRONMENT"
    COMPONENT = "COMPONENT"


class EnforcementMode(StrEnum):
    SHADOW = "SHADOW"
    ENFORCING = "ENFORCING"


class PolicyDecision(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    EXCEPTION_REQUIRED = "EXCEPTION_REQUIRED"
    UNAVAILABLE = "UNAVAILABLE"


class RuleOperator(StrEnum):
    EXISTS = "EXISTS"
    EQUALS = "EQUALS"
    NOT_EQUALS = "NOT_EQUALS"
    IN = "IN"
    GTE = "GTE"
    LTE = "LTE"


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"
    UNAVAILABLE = "UNAVAILABLE"


class ChangeStatus(StrEnum):
    DRAFT = "DRAFT"
    ASSESSED = "ASSESSED"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    SCHEDULED = "SCHEDULED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class ExceptionStatus(StrEnum):
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class GovernanceApprovalDecision(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"


class OperationalEvidenceKind(StrEnum):
    TRACEABILITY = "TRACEABILITY"
    SRE = "SRE"
    INCIDENT = "INCIDENT"
    DR = "DR"
    FINOPS = "FINOPS"


@dataclass(frozen=True, slots=True)
class PolicyDefinition:
    id: UUID
    organization_id: UUID
    key: str
    name: str
    description: str
    domain: str
    created_by_user_id: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PolicyVersion:
    id: UUID
    organization_id: UUID
    definition_id: UUID
    version: int
    lifecycle: PolicyLifecycle
    rules: tuple[dict[str, Any], ...]
    content_hash: str
    effective_from: datetime | None
    effective_until: datetime | None
    created_by_user_id: UUID
    created_at: datetime
    published_at: datetime | None = None
    retired_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PolicyAssignment:
    id: UUID
    organization_id: UUID
    definition_id: UUID
    version_id: UUID
    scope: PolicyScope
    project_id: str | None
    environment: str | None
    component_id: str | None
    mandatory: bool
    enforcement_mode: EnforcementMode
    created_by_user_id: UUID
    created_at: datetime
    activated_by_user_id: UUID | None = None
    activated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ResolvedPolicy:
    assignments: tuple[PolicyAssignment, ...]
    versions: tuple[PolicyVersion, ...]
    identity_hash: str


@dataclass(frozen=True, slots=True)
class PolicyEvaluation:
    id: UUID
    organization_id: UUID
    subject_type: str
    subject_id: str
    project_id: str | None
    environment: str | None
    component_id: str | None
    decision: PolicyDecision
    enforced_decision: PolicyDecision | None
    resolved_policy_hash: str
    resolved_policies: tuple[dict[str, Any], ...]
    reason_codes: tuple[str, ...]
    evidence_references: tuple[str, ...]
    evaluated_by_user_id: UUID
    evaluated_at: datetime


@dataclass(frozen=True, slots=True)
class ComplianceFrameworkSelection:
    id: UUID
    organization_id: UUID
    framework_key: str
    catalog_version: str
    scope: PolicyScope
    project_id: str | None
    environment: str | None
    component_id: str | None
    policy_keys: tuple[str, ...]
    enforcement_mode: EnforcementMode
    created_by_user_id: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RiskProfile:
    id: UUID
    organization_id: UUID
    key: str
    version: int
    configuration: dict[str, Any]
    content_hash: str
    created_by_user_id: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RiskAssessment:
    id: UUID
    organization_id: UUID
    project_id: str
    subject_type: str
    subject_id: str
    profile_id: UUID
    profile_version: int
    profile_hash: str
    level: RiskLevel
    score: int | None
    reason_codes: tuple[str, ...]
    evidence_references: tuple[str, ...]
    evidence_snapshot_hash: str
    evaluated_by_user_id: UUID
    evaluated_at: datetime


@dataclass(frozen=True, slots=True)
class ChangeRecord:
    id: UUID
    organization_id: UUID
    project_id: str
    change_key: str
    change_type: str
    requester_user_id: UUID
    reason: str
    component_ids: tuple[str, ...]
    environments: tuple[str, ...]
    release_bundle_id: str | None
    deployment_id: str | None
    risk_assessment_id: UUID | None
    deployment_window_start: datetime | None
    deployment_window_end: datetime | None
    rollback_plan: str
    status: ChangeStatus
    require_separation: bool
    required_quorum: int
    eligible_approver_roles: tuple[str, ...]
    allow_delegation: bool
    approval_expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class GovernanceException:
    id: UUID
    organization_id: UUID
    project_id: str
    change_id: UUID
    policy_definition_id: UUID
    policy_version_id: UUID
    policy_content_hash: str
    rule_reason_code: str
    release_bundle_id: str | None
    scope: dict[str, Any]
    justification: str
    compensating_controls: tuple[str, ...]
    requested_by_user_id: UUID
    decided_by_user_id: UUID | None
    status: ExceptionStatus
    expires_at: datetime
    created_at: datetime
    decided_at: datetime | None = None
    revoked_at: datetime | None = None
    decision_reason: str | None = None


@dataclass(frozen=True, slots=True)
class GovernanceApproval:
    id: UUID
    organization_id: UUID
    project_id: str
    change_id: UUID
    subject_hash: str
    decision: GovernanceApprovalDecision
    actor_user_id: UUID
    delegated_by_user_id: UUID | None
    reason: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class GovernanceLedgerEvent:
    id: UUID
    organization_id: UUID
    sequence: int
    actor_user_id: UUID
    subject_type: str
    subject_id: str
    event_type: str
    decision: str | None
    policy_version_id: UUID | None
    policy_hash: str | None
    risk_level: RiskLevel | None
    evidence_references: tuple[str, ...]
    previous_hash: str | None
    event_hash: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ReleaseReadinessSnapshot:
    id: UUID
    organization_id: UUID
    project_id: str
    release_bundle_id: str
    target_environment: str
    component_id: str | None
    version: int
    decision: PolicyDecision
    control_results: tuple[dict[str, Any], ...]
    evidence_references: tuple[str, ...]
    policy_hashes: tuple[str, ...]
    blockers: tuple[str, ...]
    reason_codes: tuple[str, ...]
    shadow: bool
    evaluated_by_user_id: UUID
    evaluated_at: datetime


@dataclass(frozen=True, slots=True)
class OperationalEvidenceRecord:
    id: UUID
    organization_id: UUID
    project_id: str
    environment: str
    component_id: str | None
    release_bundle_id: str | None
    kind: OperationalEvidenceKind
    provider: str
    external_reference: str
    payload: dict[str, Any]
    evidence_hash: str
    observed_at: datetime
    expires_at: datetime | None
    created_by_user_id: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class OperationalReadinessSnapshot:
    id: UUID
    organization_id: UUID
    project_id: str
    environment: str
    component_id: str | None
    release_bundle_id: str | None
    version: int
    decision: PolicyDecision
    control_results: tuple[dict[str, Any], ...]
    evidence_references: tuple[str, ...]
    policy_hashes: tuple[str, ...]
    blockers: tuple[str, ...]
    reason_codes: tuple[str, ...]
    shadow: bool
    evaluated_by_user_id: UUID
    evaluated_at: datetime
