"""DevGovOps risk, change, exception, approval and decision ledger."""

import sqlalchemy as sa

from alembic import op

revision: str = "e7a1d345f968"
down_revision: str | None = "d6f0c234e857"
branch_labels = None
depends_on = None

ORG_FK = "identity.organizations.id"


def upgrade() -> None:
    op.create_table(
        "governance_risk_profiles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], [ORG_FK], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "organization_id",
            "key",
            "version",
            name="uq_governance_risk_profile_version",
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name="uq_governance_risk_profile_org_id"
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_risk_profiles_org_key",
        "governance_risk_profiles",
        ["organization_id", "key", "version"],
        schema="oltp",
    )
    op.create_table(
        "governance_risk_assessments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("subject_type", sa.String(32), nullable=False),
        sa.Column("subject_id", sa.String(255), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("profile_version", sa.Integer(), nullable=False),
        sa.Column("profile_hash", sa.String(64), nullable=False),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("score", sa.Integer()),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("evidence_references", sa.JSON(), nullable=False),
        sa.Column("evidence_snapshot_hash", sa.String(64), nullable=False),
        sa.Column("evaluated_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], [ORG_FK], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["oltp.projects.organization_id", "oltp.projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "profile_id"],
            [
                "oltp.governance_risk_profiles.organization_id",
                "oltp.governance_risk_profiles.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name="uq_governance_risk_assessment_org_id"
        ),
        sa.CheckConstraint(
            "level IN ('LOW','MEDIUM','HIGH','CRITICAL','UNAVAILABLE')",
            name="ck_governance_risk_level",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_risk_subject",
        "governance_risk_assessments",
        ["organization_id", "project_id", "subject_type", "subject_id"],
        schema="oltp",
    )
    op.create_table(
        "governance_change_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("change_key", sa.String(64), nullable=False),
        sa.Column("change_type", sa.String(64), nullable=False),
        sa.Column("requester_user_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("component_ids", sa.JSON(), nullable=False),
        sa.Column("environments", sa.JSON(), nullable=False),
        sa.Column("release_bundle_id", sa.String(36)),
        sa.Column("deployment_id", sa.String(36)),
        sa.Column("risk_assessment_id", sa.Uuid()),
        sa.Column("deployment_window_start", sa.DateTime(timezone=True)),
        sa.Column("deployment_window_end", sa.DateTime(timezone=True)),
        sa.Column("rollback_plan", sa.Text(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("require_separation", sa.Boolean(), nullable=False),
        sa.Column("required_quorum", sa.Integer(), nullable=False),
        sa.Column("eligible_approver_roles", sa.JSON(), nullable=False),
        sa.Column("allow_delegation", sa.Boolean(), nullable=False),
        sa.Column("approval_expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], [ORG_FK], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["oltp.projects.organization_id", "oltp.projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "risk_assessment_id"],
            [
                "oltp.governance_risk_assessments.organization_id",
                "oltp.governance_risk_assessments.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "organization_id", "change_key", name="uq_governance_change_key"
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name="uq_governance_change_org_id"
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT','ASSESSED','PENDING_APPROVAL','APPROVED',"
            "'REJECTED','SCHEDULED','COMPLETED','CANCELLED')",
            name="ck_governance_change_status",
        ),
        sa.CheckConstraint("required_quorum >= 1", name="ck_governance_change_quorum"),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_changes_scope",
        "governance_change_records",
        ["organization_id", "project_id", "created_at"],
        schema="oltp",
    )
    op.create_table(
        "governance_exceptions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("change_id", sa.Uuid(), nullable=False),
        sa.Column("policy_definition_id", sa.Uuid(), nullable=False),
        sa.Column("policy_version_id", sa.Uuid(), nullable=False),
        sa.Column("policy_content_hash", sa.String(64), nullable=False),
        sa.Column("rule_reason_code", sa.String(100), nullable=False),
        sa.Column("release_bundle_id", sa.String(36)),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column("justification", sa.Text(), nullable=False),
        sa.Column("compensating_controls", sa.JSON(), nullable=False),
        sa.Column("requested_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("decided_by_user_id", sa.Uuid()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("decision_reason", sa.Text()),
        sa.ForeignKeyConstraint(["organization_id"], [ORG_FK], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["organization_id", "change_id"],
            [
                "oltp.governance_change_records.organization_id",
                "oltp.governance_change_records.id",
            ],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "policy_definition_id"],
            [
                "oltp.governance_policy_definitions.organization_id",
                "oltp.governance_policy_definitions.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "policy_definition_id", "policy_version_id"],
            [
                "oltp.governance_policy_versions.organization_id",
                "oltp.governance_policy_versions.definition_id",
                "oltp.governance_policy_versions.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('REQUESTED','APPROVED','REJECTED','REVOKED','EXPIRED')",
            name="ck_governance_exception_status",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_exceptions_scope",
        "governance_exceptions",
        ["organization_id", "project_id", "change_id"],
        schema="oltp",
    )
    op.create_table(
        "governance_approvals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("change_id", sa.Uuid(), nullable=False),
        sa.Column("subject_hash", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=False),
        sa.Column("delegated_by_user_id", sa.Uuid()),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], [ORG_FK], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["organization_id", "change_id"],
            [
                "oltp.governance_change_records.organization_id",
                "oltp.governance_change_records.id",
            ],
            ondelete="CASCADE",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_approvals_change",
        "governance_approvals",
        ["organization_id", "change_id", "created_at"],
        schema="oltp",
    )
    op.create_table(
        "governance_decision_ledger",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", sa.String(64), nullable=False),
        sa.Column("subject_id", sa.String(255), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(32)),
        sa.Column("policy_version_id", sa.Uuid()),
        sa.Column("policy_hash", sa.String(64)),
        sa.Column("risk_level", sa.String(16)),
        sa.Column("evidence_references", sa.JSON(), nullable=False),
        sa.Column("previous_hash", sa.String(64)),
        sa.Column("event_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], [ORG_FK], ondelete="RESTRICT"),
        sa.UniqueConstraint(
            "organization_id", "sequence", name="uq_governance_ledger_sequence"
        ),
        sa.UniqueConstraint(
            "organization_id", "event_hash", name="uq_governance_ledger_hash"
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_ledger_subject",
        "governance_decision_ledger",
        ["organization_id", "subject_type", "subject_id", "sequence"],
        schema="oltp",
    )


def downgrade() -> None:
    for table in (
        "governance_decision_ledger",
        "governance_approvals",
        "governance_exceptions",
        "governance_change_records",
        "governance_risk_assessments",
        "governance_risk_profiles",
    ):
        op.drop_table(table, schema="oltp")
