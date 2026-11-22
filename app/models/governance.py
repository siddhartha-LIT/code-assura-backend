from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.identity import OrganizationModel


class GovernancePolicyDefinitionModel(Base):
    __tablename__ = "governance_policy_definitions"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "key", name="uq_governance_policy_definition_key"
        ),
        UniqueConstraint(
            "organization_id",
            "id",
            name="uq_governance_policy_definition_org_id",
        ),
        Index(
            "ix_governance_policy_definition_domain",
            "organization_id",
            "domain",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(OrganizationModel.id, ondelete="CASCADE"),
        nullable=False,
    )
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    domain: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernancePolicyVersionModel(Base):
    __tablename__ = "governance_policy_versions"
    __table_args__ = (
        UniqueConstraint(
            "definition_id", "version", name="uq_governance_policy_version"
        ),
        UniqueConstraint(
            "organization_id",
            "definition_id",
            "id",
            name="uq_governance_policy_version_org_definition_id",
        ),
        ForeignKeyConstraint(
            ["organization_id", "definition_id"],
            [
                "governance_policy_definitions.organization_id",
                "governance_policy_definitions.id",
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "lifecycle IN ('DRAFT','VALIDATED','PUBLISHED','RETIRED')",
            name="ck_governance_policy_version_lifecycle",
        ),
        CheckConstraint(
            "effective_until IS NULL OR effective_from IS NULL "
            "OR effective_until > effective_from",
            name="ck_governance_policy_effective_window",
        ),
        Index(
            "ix_governance_policy_versions_org_definition",
            "organization_id",
            "definition_id",
            "version",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(OrganizationModel.id, ondelete="CASCADE"),
        nullable=False,
    )
    definition_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    lifecycle: Mapped[str] = mapped_column(String(16), nullable=False)
    rules: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GovernancePolicyAssignmentModel(Base):
    __tablename__ = "governance_policy_assignments"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('ORGANIZATION','PROJECT','ENVIRONMENT','COMPONENT')",
            name="ck_governance_policy_assignment_scope",
        ),
        CheckConstraint(
            "enforcement_mode IN ('SHADOW','ENFORCING')",
            name="ck_governance_policy_assignment_mode",
        ),
        CheckConstraint(
            "(scope = 'ORGANIZATION' AND project_id IS NULL "
            "AND environment IS NULL AND component_id IS NULL) OR "
            "(scope = 'PROJECT' AND project_id IS NOT NULL "
            "AND environment IS NULL AND component_id IS NULL) OR "
            "(scope = 'ENVIRONMENT' AND project_id IS NOT NULL "
            "AND environment IS NOT NULL AND component_id IS NULL) OR "
            "(scope = 'COMPONENT' AND project_id IS NOT NULL "
            "AND component_id IS NOT NULL)",
            name="ck_governance_policy_assignment_scope_fields",
        ),
        ForeignKeyConstraint(
            ["organization_id", "definition_id"],
            [
                "governance_policy_definitions.organization_id",
                "governance_policy_definitions.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "definition_id", "version_id"],
            [
                "governance_policy_versions.organization_id",
                "governance_policy_versions.definition_id",
                "governance_policy_versions.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_governance_policy_assignment_resolution",
            "organization_id",
            "project_id",
            "environment",
            "component_id",
        ),
        Index(
            "uq_governance_policy_assignment_scope",
            "organization_id",
            "definition_id",
            "scope",
            "project_id",
            "environment",
            "component_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(OrganizationModel.id, ondelete="CASCADE"),
        nullable=False,
    )
    definition_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    project_id: Mapped[str | None] = mapped_column(String(36))
    environment: Mapped[str | None] = mapped_column(String(64))
    component_id: Mapped[str | None] = mapped_column(String(36))
    mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enforcement_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="SHADOW"
    )
    created_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    activated_by_user_id: Mapped[UUID | None] = mapped_column(Uuid)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GovernancePolicyEvaluationModel(Base):
    __tablename__ = "governance_policy_evaluations"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('PASS','FAIL','EXCEPTION_REQUIRED','UNAVAILABLE')",
            name="ck_governance_policy_evaluation_decision",
        ),
        CheckConstraint(
            "enforced_decision IS NULL OR enforced_decision IN "
            "('PASS','FAIL','EXCEPTION_REQUIRED','UNAVAILABLE')",
            name="ck_governance_policy_enforced_decision",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_governance_evaluations_subject",
            "organization_id",
            "subject_type",
            "subject_id",
            "evaluated_at",
        ),
        Index(
            "ix_governance_evaluations_scope",
            "organization_id",
            "project_id",
            "environment",
            "component_id",
            "evaluated_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(OrganizationModel.id, ondelete="CASCADE"),
        nullable=False,
    )
    subject_type: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(255), nullable=False)
    project_id: Mapped[str | None] = mapped_column(String(36))
    environment: Mapped[str | None] = mapped_column(String(64))
    component_id: Mapped[str | None] = mapped_column(String(36))
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    enforced_decision: Mapped[str | None] = mapped_column(String(32))
    resolved_policy_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    resolved_policies: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    evidence_references: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    evaluated_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernanceComplianceFrameworkSelectionModel(Base):
    __tablename__ = "governance_compliance_framework_selections"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('ORGANIZATION','PROJECT','ENVIRONMENT','COMPONENT')",
            name="ck_governance_framework_selection_scope",
        ),
        CheckConstraint(
            "enforcement_mode = 'SHADOW'",
            name="ck_governance_framework_selection_shadow",
        ),
        CheckConstraint(
            "(scope = 'ORGANIZATION' AND project_id IS NULL "
            "AND environment IS NULL AND component_id IS NULL) OR "
            "(scope = 'PROJECT' AND project_id IS NOT NULL "
            "AND environment IS NULL AND component_id IS NULL) OR "
            "(scope = 'ENVIRONMENT' AND project_id IS NOT NULL "
            "AND environment IS NOT NULL AND component_id IS NULL) OR "
            "(scope = 'COMPONENT' AND project_id IS NOT NULL "
            "AND component_id IS NOT NULL)",
            name="ck_governance_framework_selection_scope_fields",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index(
            "uq_governance_framework_selection_scope",
            "organization_id",
            "framework_key",
            "scope",
            "project_id",
            "environment",
            "component_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_governance_framework_selection_scope",
            "organization_id",
            "project_id",
            "environment",
            "component_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    framework_key: Mapped[str] = mapped_column(String(32), nullable=False)
    catalog_version: Mapped[str] = mapped_column(String(32), nullable=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    project_id: Mapped[str | None] = mapped_column(String(36))
    environment: Mapped[str | None] = mapped_column(String(64))
    component_id: Mapped[str | None] = mapped_column(String(36))
    policy_keys: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    enforcement_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="SHADOW"
    )
    created_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernanceRiskProfileModel(Base):
    __tablename__ = "governance_risk_profiles"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "key",
            "version",
            name="uq_governance_risk_profile_version",
        ),
        UniqueConstraint(
            "organization_id", "id", name="uq_governance_risk_profile_org_id"
        ),
        Index(
            "ix_governance_risk_profiles_org_key", "organization_id", "key", "version"
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    configuration: Mapped[dict] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernanceRiskAssessmentModel(Base):
    __tablename__ = "governance_risk_assessments"
    __table_args__ = (
        CheckConstraint(
            "level IN ('LOW','MEDIUM','HIGH','CRITICAL','UNAVAILABLE')",
            name="ck_governance_risk_level",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "profile_id"],
            [
                "governance_risk_profiles.organization_id",
                "governance_risk_profiles.id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "organization_id", "id", name="uq_governance_risk_assessment_org_id"
        ),
        Index(
            "ix_governance_risk_subject",
            "organization_id",
            "project_id",
            "subject_type",
            "subject_id",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    subject_type: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(255), nullable=False)
    profile_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    profile_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False)
    score: Mapped[int | None] = mapped_column(Integer)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    evidence_references: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    evidence_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    evaluated_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernanceChangeRecordModel(Base):
    __tablename__ = "governance_change_records"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "change_key", name="uq_governance_change_key"
        ),
        CheckConstraint(
            "status IN ('DRAFT','ASSESSED','PENDING_APPROVAL','APPROVED',"
            "'REJECTED','SCHEDULED','COMPLETED','CANCELLED')",
            name="ck_governance_change_status",
        ),
        CheckConstraint("required_quorum >= 1", name="ck_governance_change_quorum"),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "risk_assessment_id"],
            [
                "governance_risk_assessments.organization_id",
                "governance_risk_assessments.id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "id", name="uq_governance_change_org_id"),
        Index(
            "ix_governance_changes_scope", "organization_id", "project_id", "created_at"
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    change_key: Mapped[str] = mapped_column(String(64), nullable=False)
    change_type: Mapped[str] = mapped_column(String(64), nullable=False)
    requester_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    component_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    environments: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    release_bundle_id: Mapped[str | None] = mapped_column(String(36))
    deployment_id: Mapped[str | None] = mapped_column(String(36))
    risk_assessment_id: Mapped[UUID | None] = mapped_column(Uuid)
    deployment_window_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    deployment_window_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    rollback_plan: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    require_separation: Mapped[bool] = mapped_column(Boolean, nullable=False)
    required_quorum: Mapped[int] = mapped_column(Integer, nullable=False)
    eligible_approver_roles: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    allow_delegation: Mapped[bool] = mapped_column(Boolean, nullable=False)
    approval_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernanceExceptionModel(Base):
    __tablename__ = "governance_exceptions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('REQUESTED','APPROVED','REJECTED','REVOKED','EXPIRED')",
            name="ck_governance_exception_status",
        ),
        ForeignKeyConstraint(
            ["organization_id", "change_id"],
            [
                "governance_change_records.organization_id",
                "governance_change_records.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "policy_definition_id"],
            [
                "governance_policy_definitions.organization_id",
                "governance_policy_definitions.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "policy_definition_id", "policy_version_id"],
            [
                "governance_policy_versions.organization_id",
                "governance_policy_versions.definition_id",
                "governance_policy_versions.id",
            ],
            ondelete="RESTRICT",
        ),
        Index(
            "ix_governance_exceptions_scope",
            "organization_id",
            "project_id",
            "change_id",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    change_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    policy_definition_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    policy_version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    policy_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_reason_code: Mapped[str] = mapped_column(String(100), nullable=False)
    release_bundle_id: Mapped[str | None] = mapped_column(String(36))
    scope: Mapped[dict] = mapped_column(JSON, nullable=False)
    justification: Mapped[str] = mapped_column(Text, nullable=False)
    compensating_controls: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    requested_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    decided_by_user_id: Mapped[UUID | None] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)


class GovernanceApprovalModel(Base):
    __tablename__ = "governance_approvals"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "change_id",
            "actor_user_id",
            name="uq_governance_approval_change_actor",
        ),
        ForeignKeyConstraint(
            ["organization_id", "change_id"],
            [
                "governance_change_records.organization_id",
                "governance_change_records.id",
            ],
            ondelete="CASCADE",
        ),
        Index(
            "ix_governance_approvals_change",
            "organization_id",
            "change_id",
            "created_at",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    change_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    subject_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    delegated_by_user_id: Mapped[UUID | None] = mapped_column(Uuid)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernanceLedgerEventModel(Base):
    __tablename__ = "governance_decision_ledger"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "sequence", name="uq_governance_ledger_sequence"
        ),
        UniqueConstraint(
            "organization_id", "event_hash", name="uq_governance_ledger_hash"
        ),
        Index(
            "ix_governance_ledger_subject",
            "organization_id",
            "subject_type",
            "subject_id",
            "sequence",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="RESTRICT"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    actor_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    subject_type: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str | None] = mapped_column(String(32))
    policy_version_id: Mapped[UUID | None] = mapped_column(Uuid)
    policy_hash: Mapped[str | None] = mapped_column(String(64))
    risk_level: Mapped[str | None] = mapped_column(String(16))
    evidence_references: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    previous_hash: Mapped[str | None] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernanceReleaseReadinessModel(Base):
    __tablename__ = "governance_release_readiness_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "decision IN ('PASS','FAIL','EXCEPTION_REQUIRED','UNAVAILABLE')",
            name="ck_governance_readiness_decision",
        ),
        Index(
            "uq_governance_readiness_version",
            "organization_id",
            "project_id",
            "release_bundle_id",
            "target_environment",
            "component_id",
            "version",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_governance_readiness_scope",
            "organization_id",
            "project_id",
            "target_environment",
            "evaluated_at",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    release_bundle_id: Mapped[str] = mapped_column(String(36), nullable=False)
    target_environment: Mapped[str] = mapped_column(String(64), nullable=False)
    component_id: Mapped[str | None] = mapped_column(String(36))
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    control_results: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    evidence_references: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    policy_hashes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    blockers: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    shadow: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    evaluated_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernanceOperationalEvidenceModel(Base):
    __tablename__ = "governance_operational_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "kind IN ('TRACEABILITY','SRE','INCIDENT','DR','FINOPS')",
            name="ck_governance_operational_evidence_kind",
        ),
        Index(
            "ix_governance_operational_evidence_scope",
            "organization_id",
            "project_id",
            "environment",
            "component_id",
            "kind",
            "observed_at",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    environment: Mapped[str] = mapped_column(String(64), nullable=False)
    component_id: Mapped[str | None] = mapped_column(String(36))
    release_bundle_id: Mapped[str | None] = mapped_column(String(36))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    provider: Mapped[str] = mapped_column(String(128), nullable=False)
    external_reference: Mapped[str] = mapped_column(String(1024), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class GovernanceOperationalReadinessModel(Base):
    __tablename__ = "governance_operational_readiness_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "decision IN ('PASS','FAIL','EXCEPTION_REQUIRED','UNAVAILABLE')",
            name="ck_governance_operational_readiness_decision",
        ),
        Index(
            "uq_governance_operational_readiness_version",
            "organization_id",
            "project_id",
            "environment",
            "component_id",
            "release_bundle_id",
            "version",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_governance_operational_readiness_scope",
            "organization_id",
            "project_id",
            "environment",
            "evaluated_at",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    environment: Mapped[str] = mapped_column(String(64), nullable=False)
    component_id: Mapped[str | None] = mapped_column(String(36))
    release_bundle_id: Mapped[str | None] = mapped_column(String(36))
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    control_results: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    evidence_references: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    policy_hashes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    blockers: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    shadow: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    evaluated_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
