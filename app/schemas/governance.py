import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.domain.governance import (
    ChangeStatus,
    EnforcementMode,
    ExceptionStatus,
    GovernanceApprovalDecision,
    OperationalEvidenceKind,
    PolicyDecision,
    PolicyLifecycle,
    PolicyScope,
    RiskLevel,
    RuleOperator,
)

PolicyValue = str | int | float | bool | None | list[str | int | float | bool]


class GovernanceRuleWrite(BaseModel):
    evidence_key: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,127}$")
    operator: RuleOperator
    expected: PolicyValue = None
    failure_result: Literal["FAIL", "EXCEPTION_REQUIRED"] = "FAIL"
    missing_result: Literal["FAIL", "EXCEPTION_REQUIRED", "UNAVAILABLE"] = "UNAVAILABLE"
    reason_code: str = Field(pattern=r"^GOV_[A-Z0-9_]{3,96}$")
    waivable: bool = True
    readiness_control: str | None = Field(
        default=None, pattern=r"^[a-z][a-z0-9_-]{1,63}$"
    )
    readiness_mandatory: bool | None = None

    @model_validator(mode="after")
    def validate_operator_value(self):
        if (self.readiness_control is None) != (self.readiness_mandatory is None):
            raise ValueError(
                "readiness_control and readiness_mandatory must be configured together"
            )
        if self.operator is RuleOperator.EXISTS and self.expected is not None:
            raise ValueError("EXISTS must not define expected")
        if self.operator is RuleOperator.IN and (
            not isinstance(self.expected, list) or not self.expected
        ):
            raise ValueError("IN requires a non-empty scalar list")
        if self.operator in {RuleOperator.GTE, RuleOperator.LTE} and (
            isinstance(self.expected, bool)
            or not isinstance(self.expected, (int, float))
        ):
            raise ValueError("GTE/LTE require a numeric expected value")
        if self.operator in {RuleOperator.EQUALS, RuleOperator.NOT_EQUALS} and (
            self.expected is None or isinstance(self.expected, list)
        ):
            raise ValueError("EQUALS/NOT_EQUALS require a scalar expected value")
        return self


class PolicyDefinitionWrite(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_.-]{2,127}$")
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=4000)
    domain: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,63}$")


class PolicyDefinitionResponse(PolicyDefinitionWrite):
    id: UUID
    organization_id: UUID
    created_by_user_id: UUID
    created_at: datetime


class PolicyVersionWrite(BaseModel):
    rules: list[GovernanceRuleWrite] = Field(min_length=1, max_length=100)

    @field_validator("rules")
    @classmethod
    def unique_reason_codes(cls, rules):
        codes = [item.reason_code for item in rules]
        if len(codes) != len(set(codes)):
            raise ValueError("reason codes must be unique within a policy version")
        return rules


class PolicyVersionResponse(BaseModel):
    id: UUID
    organization_id: UUID
    definition_id: UUID
    version: int
    lifecycle: PolicyLifecycle
    rules: list[dict[str, Any]]
    content_hash: str
    effective_from: datetime | None
    effective_until: datetime | None
    created_by_user_id: UUID
    created_at: datetime
    published_at: datetime | None
    retired_at: datetime | None


class PolicyPublishWrite(BaseModel):
    effective_from: datetime | None = None
    effective_until: datetime | None = None

    @field_validator("effective_from", "effective_until")
    @classmethod
    def timezone_required(cls, value):
        if value is not None and value.utcoffset() is None:
            raise ValueError("effective dates must include a timezone")
        return value

    @model_validator(mode="after")
    def valid_window(self):
        if (
            self.effective_from is not None
            and self.effective_until is not None
            and self.effective_until <= self.effective_from
        ):
            raise ValueError("effective_until must be after effective_from")
        return self


class PolicyAssignmentWrite(BaseModel):
    definition_id: UUID
    version_id: UUID
    scope: PolicyScope
    project_id: UUID | None = None
    environment: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    component_id: UUID | None = None
    mandatory: bool = False

    @model_validator(mode="after")
    def valid_scope(self):
        if self.scope is PolicyScope.ORGANIZATION:
            if any((self.project_id, self.environment, self.component_id)):
                raise ValueError("organization scope cannot include child identifiers")
        elif self.scope is PolicyScope.PROJECT:
            if not self.project_id or self.environment or self.component_id:
                raise ValueError("project scope requires only project_id")
        elif self.scope is PolicyScope.ENVIRONMENT:
            if not self.project_id or not self.environment or self.component_id:
                raise ValueError(
                    "environment scope requires project_id and environment"
                )
        elif self.scope is PolicyScope.COMPONENT:
            if not self.project_id or not self.component_id:
                raise ValueError("component scope requires project_id and component_id")
        return self


class PolicyAssignmentResponse(BaseModel):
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
    activated_by_user_id: UUID | None
    activated_at: datetime | None


FrameworkKey = Literal["HIPAA", "SOC2", "ISO27001", "GDPR", "PCIDSS", "NISTCSF", "DORA"]


class ComplianceFrameworkSelectionWrite(BaseModel):
    framework_key: FrameworkKey
    scope: PolicyScope
    project_id: UUID | None = None
    environment: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    component_id: UUID | None = None
    policy_keys: list[str] = Field(min_length=1, max_length=50)

    @field_validator("policy_keys")
    @classmethod
    def valid_policy_keys(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("policy keys must be unique")
        for value in values:
            if not re.fullmatch(r"[a-z][a-z0-9_.-]{2,127}", value):
                raise ValueError("policy key is invalid")
        return values

    @model_validator(mode="after")
    def valid_scope(self):
        PolicyAssignmentWrite(
            definition_id=UUID(int=0),
            version_id=UUID(int=0),
            scope=self.scope,
            project_id=self.project_id,
            environment=self.environment,
            component_id=self.component_id,
        )
        return self


class ComplianceFrameworkSelectionResponse(BaseModel):
    id: UUID
    organization_id: UUID
    framework_key: FrameworkKey
    catalog_version: str
    scope: PolicyScope
    project_id: str | None
    environment: str | None
    component_id: str | None
    policy_keys: list[str]
    enforcement_mode: Literal["SHADOW"]
    created_by_user_id: UUID
    created_at: datetime


class ComplianceFrameworkControlCoverage(BaseModel):
    policy_key: str
    references: list[str]
    definition_id: UUID | None
    published_version_id: UUID | None
    assignment_ids: list[UUID]
    status: Literal["COVERED", "PARTIAL", "MISSING"]
    evidence_status: Literal["AVAILABLE", "UNAVAILABLE"]
    evidence_references: list[str]


class ComplianceFrameworkCoverageResponse(BaseModel):
    selection: ComplianceFrameworkSelectionResponse
    framework: dict[str, Any]
    coverage_percent: int
    covered_controls: int
    total_controls: int
    controls: list[ComplianceFrameworkControlCoverage]
    disclaimer: str


class PolicyEvaluationWrite(BaseModel):
    subject_type: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,63}$")
    subject_id: str = Field(min_length=1, max_length=255)
    project_id: UUID | None = None
    environment: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    component_id: UUID | None = None
    evidence: dict[str, PolicyValue] = Field(default_factory=dict)
    evidence_references: list[str] = Field(default_factory=list, max_length=200)

    @field_validator("evidence")
    @classmethod
    def valid_evidence_keys(cls, evidence):
        import re

        pattern = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
        if len(evidence) > 500 or any(not pattern.fullmatch(key) for key in evidence):
            raise ValueError("evidence keys are invalid or exceed the bounded limit")
        return evidence

    @field_validator("evidence_references")
    @classmethod
    def bounded_references(cls, references):
        import re

        pattern = re.compile(
            r"^[a-z][a-z0-9_-]{1,63}:"
            r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,959}$"
        )
        if any(not pattern.fullmatch(value) for value in references):
            raise ValueError("evidence references must be opaque identifiers")
        return references


class PolicyEvaluationResponse(BaseModel):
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
    resolved_policies: list[dict[str, Any]]
    reason_codes: list[str]
    evidence_references: list[str]
    evaluated_by_user_id: UUID
    evaluated_at: datetime


class RiskProfileWrite(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,63}$")
    thresholds: dict[RiskLevel, int]
    weights: dict[str, int]
    required_evidence: list[str] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def valid_configuration(self):
        levels = (
            RiskLevel.LOW,
            RiskLevel.MEDIUM,
            RiskLevel.HIGH,
            RiskLevel.CRITICAL,
        )
        if set(self.thresholds) != set(levels):
            raise ValueError("all four risk thresholds are required")
        ordered = [self.thresholds[level] for level in levels]
        if (
            min(ordered) < 0
            or max(ordered) > 100
            or any(
                right <= left
                for left, right in zip(ordered, ordered[1:], strict=False)
            )
        ):
            raise ValueError(
                "risk thresholds must be ordered LOW < MEDIUM < HIGH < CRITICAL"
            )
        if any(value < 0 or value > 100 for value in self.weights.values()):
            raise ValueError("risk weights must be between 0 and 100")
        return self


class RiskAssessmentWrite(BaseModel):
    project_id: UUID
    subject_type: str = Field(pattern=r"^(release|change|deployment)$")
    subject_id: str = Field(min_length=1, max_length=255)
    profile_id: UUID
    environment: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    change_impact: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    security_findings: dict[str, int] | None = None
    tests_passed: bool | None = None
    rollback_ready: bool | None = None
    evidence_references: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("evidence_references")
    @classmethod
    def safe_references(cls, values):
        import re

        pattern = re.compile(
            r"^[a-z][a-z0-9_-]{1,63}:[A-Za-z0-9][A-Za-z0-9._:/@-]{0,959}$"
        )
        if any(not pattern.fullmatch(value) for value in values):
            raise ValueError("evidence references must be opaque identifiers")
        return values


class ChangeRecordWrite(BaseModel):
    project_id: UUID
    change_type: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,63}$")
    reason: str = Field(min_length=3, max_length=2000)
    component_ids: list[UUID] = Field(min_length=1, max_length=100)
    environments: list[str] = Field(min_length=1, max_length=32)
    release_bundle_id: UUID | None = None
    deployment_id: UUID | None = None
    deployment_window_start: datetime | None = None
    deployment_window_end: datetime | None = None
    rollback_plan: str = Field(min_length=3, max_length=4000)
    require_separation: bool = True
    required_quorum: int = Field(default=1, ge=1, le=20)
    eligible_approver_roles: list[str] = Field(
        default_factory=lambda: ["approver", "organization_owner"],
        min_length=1,
        max_length=20,
    )
    allow_delegation: bool = False
    approval_expires_at: datetime | None = None

    @model_validator(mode="after")
    def valid_window(self):
        if self.deployment_window_start and self.deployment_window_end:
            if self.deployment_window_end <= self.deployment_window_start:
                raise ValueError("deployment window end must follow start")
        if len(set(self.component_ids)) != len(self.component_ids):
            raise ValueError("component IDs must be unique")
        if len(set(self.environments)) != len(self.environments):
            raise ValueError("environments must be unique")
        for value in (
            self.deployment_window_start,
            self.deployment_window_end,
            self.approval_expires_at,
        ):
            if value is not None and value.utcoffset() is None:
                raise ValueError("change timestamps must include a timezone")
        return self


class ChangeTransitionWrite(BaseModel):
    status: ChangeStatus
    risk_assessment_id: UUID | None = None


class GovernanceExceptionWrite(BaseModel):
    change_id: UUID
    policy_version_id: UUID
    rule_reason_code: str = Field(pattern=r"^GOV_[A-Z0-9_]{3,96}$")
    scope: dict[str, str] = Field(min_length=1, max_length=4)
    justification: str = Field(min_length=10, max_length=2000)
    compensating_controls: list[str] = Field(min_length=1, max_length=50)
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def timezone_required(cls, value):
        if value.utcoffset() is None:
            raise ValueError("exception expiry must include a timezone")
        return value

    @field_validator("scope")
    @classmethod
    def valid_scope(cls, value):
        allowed = {"project_id", "environment", "component_id", "release_bundle_id"}
        if "project_id" not in value or not set(value).issubset(allowed):
            raise ValueError("exception scope requires project_id and known scope keys")
        return value


class ExceptionDecisionWrite(BaseModel):
    decision: Literal["APPROVE", "REJECT", "REVOKE"]
    reason: str = Field(min_length=3, max_length=1000)


class GovernanceApprovalWrite(BaseModel):
    decision: GovernanceApprovalDecision
    reason: str = Field(min_length=3, max_length=1000)
    delegated_by_user_id: UUID | None = None


class RiskProfileResponse(BaseModel):
    id: UUID
    organization_id: UUID
    key: str
    version: int
    configuration: dict[str, Any]
    content_hash: str
    created_by_user_id: UUID
    created_at: datetime


class RiskAssessmentResponse(BaseModel):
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
    reason_codes: list[str]
    evidence_references: list[str]
    evidence_snapshot_hash: str
    evaluated_by_user_id: UUID
    evaluated_at: datetime


class ChangeRecordResponse(BaseModel):
    id: UUID
    organization_id: UUID
    project_id: str
    change_key: str
    change_type: str
    requester_user_id: UUID
    reason: str
    component_ids: list[str]
    environments: list[str]
    release_bundle_id: str | None
    deployment_id: str | None
    risk_assessment_id: UUID | None
    deployment_window_start: datetime | None
    deployment_window_end: datetime | None
    rollback_plan: str
    status: ChangeStatus
    require_separation: bool
    required_quorum: int
    eligible_approver_roles: list[str]
    allow_delegation: bool
    approval_expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


class GovernanceExceptionResponse(BaseModel):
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
    compensating_controls: list[str]
    requested_by_user_id: UUID
    decided_by_user_id: UUID | None
    status: ExceptionStatus
    expires_at: datetime
    created_at: datetime
    decided_at: datetime | None
    revoked_at: datetime | None
    decision_reason: str | None


class GovernanceApprovalResponse(BaseModel):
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


class LedgerEventResponse(BaseModel):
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
    evidence_references: list[str]
    previous_hash: str | None
    event_hash: str
    created_at: datetime


class ReleaseReadinessWrite(BaseModel):
    project_id: UUID
    release_bundle_id: UUID
    target_environment: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    component_id: UUID | None = None


class ReleaseReadinessResponse(BaseModel):
    id: UUID
    organization_id: UUID
    project_id: str
    release_bundle_id: str
    target_environment: str
    component_id: str | None
    version: int
    decision: PolicyDecision
    control_results: list[dict[str, Any]]
    evidence_references: list[str]
    policy_hashes: list[str]
    blockers: list[str]
    reason_codes: list[str]
    shadow: bool
    evaluated_by_user_id: UUID
    evaluated_at: datetime


class OperationalEvidenceWrite(BaseModel):
    project_id: UUID
    environment: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    component_id: UUID | None = None
    release_bundle_id: UUID | None = None
    kind: OperationalEvidenceKind
    provider: str = Field(pattern=r"^[a-z][a-z0-9_.-]{1,127}$")
    external_reference: str = Field(
        pattern=(
            r"^[a-z][a-z0-9_-]{1,63}:"
            r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,959}$"
        )
    )
    payload: dict[str, Any]
    observed_at: datetime
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def validate_evidence(self):
        if self.observed_at.tzinfo is None:
            raise ValueError("observed_at must include a timezone")
        if self.observed_at > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("observed_at cannot be in the future")
        if self.expires_at is not None and self.expires_at.tzinfo is None:
            raise ValueError("expires_at must include a timezone")
        if self.expires_at is not None and self.expires_at <= self.observed_at:
            raise ValueError("expires_at must be after observed_at")
        encoded = json.dumps(self.payload, sort_keys=True, default=str)
        if len(encoded.encode()) > 65_536:
            raise ValueError("operational evidence payload exceeds 64 KiB")
        forbidden = {"secret", "password", "token", "credential", "private_key"}

        def inspect(value: Any) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    if not isinstance(key, str):
                        raise ValueError("operational evidence keys must be strings")
                    parts = key.casefold().replace("-", "_").split("_")
                    if any(part in forbidden for part in parts):
                        raise ValueError(
                            "operational evidence must not contain credentials"
                        )
                    inspect(child)
            elif isinstance(value, list):
                if len(value) > 500:
                    raise ValueError("operational evidence list exceeds 500 items")
                for child in value:
                    inspect(child)
            elif value is not None and not isinstance(value, (str, int, float, bool)):
                raise ValueError("operational evidence payload must be JSON compatible")

        inspect(self.payload)
        return self


class OperationalEvidenceResponse(BaseModel):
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


class OperationalReadinessWrite(BaseModel):
    project_id: UUID
    environment: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    component_id: UUID | None = None
    release_bundle_id: UUID | None = None


class OperationalReadinessResponse(BaseModel):
    id: UUID
    organization_id: UUID
    project_id: str
    environment: str
    component_id: str | None
    release_bundle_id: str | None
    version: int
    decision: PolicyDecision
    control_results: list[dict[str, Any]]
    evidence_references: list[str]
    policy_hashes: list[str]
    blockers: list[str]
    reason_codes: list[str]
    shadow: bool
    evaluated_by_user_id: UUID
    evaluated_at: datetime


class GovernanceTraceabilityNodeResponse(BaseModel):
    key: str
    label: str
    status: Literal["AVAILABLE", "NOT_AVAILABLE"]
    references: list[str]


class GovernanceFeedbackLinkResponse(BaseModel):
    key: str
    label: str
    status: Literal["LINKED", "NOT_AVAILABLE"]
    source_references: list[str]
    action_references: list[str]


class GovernanceTraceabilityResponse(BaseModel):
    project_id: str
    environment: str
    component_id: str | None
    availability: Literal["AVAILABLE", "STALE", "NOT_AVAILABLE"]
    evidence_id: UUID | None
    observed_at: datetime | None
    nodes: list[GovernanceTraceabilityNodeResponse]
    feedback_links: list[GovernanceFeedbackLinkResponse]


class GovernanceKpiMetricResponse(BaseModel):
    key: str
    label: str
    value: Any | None
    unit: str | None = None
    availability: Literal["AVAILABLE", "NOT_AVAILABLE"]
    source: str


class GovernanceKpiDashboardResponse(BaseModel):
    project_id: str
    environment: str | None
    generated_at: datetime
    metrics: list[GovernanceKpiMetricResponse]
