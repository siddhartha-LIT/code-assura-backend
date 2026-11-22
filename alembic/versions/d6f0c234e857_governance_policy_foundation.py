"""Tenant-scoped governance policy foundation."""

import sqlalchemy as sa

from alembic import op

revision: str = "d6f0c234e857"
down_revision: str | None = "c5e9b123d746"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "governance_policy_definitions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("domain", sa.String(64), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["identity.organizations.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "organization_id", "key", name="uq_governance_policy_definition_key"
        ),
        sa.UniqueConstraint(
            "organization_id",
            "id",
            name="uq_governance_policy_definition_org_id",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_policy_definition_domain",
        "governance_policy_definitions",
        ["organization_id", "domain"],
        schema="oltp",
    )
    op.create_table(
        "governance_policy_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("definition_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("lifecycle", sa.String(16), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True)),
        sa.Column("effective_until", sa.DateTime(timezone=True)),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["identity.organizations.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "definition_id"],
            [
                "oltp.governance_policy_definitions.organization_id",
                "oltp.governance_policy_definitions.id",
            ],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "definition_id", "version", name="uq_governance_policy_version"
        ),
        sa.UniqueConstraint(
            "organization_id",
            "definition_id",
            "id",
            name="uq_governance_policy_version_org_definition_id",
        ),
        sa.CheckConstraint(
            "lifecycle IN ('DRAFT','VALIDATED','PUBLISHED','RETIRED')",
            name="ck_governance_policy_version_lifecycle",
        ),
        sa.CheckConstraint(
            "effective_until IS NULL OR effective_from IS NULL "
            "OR effective_until > effective_from",
            name="ck_governance_policy_effective_window",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_policy_versions_org_definition",
        "governance_policy_versions",
        ["organization_id", "definition_id", "version"],
        schema="oltp",
    )
    op.create_table(
        "governance_policy_assignments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("definition_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("project_id", sa.String(36)),
        sa.Column("environment", sa.String(64)),
        sa.Column("component_id", sa.String(36)),
        sa.Column("mandatory", sa.Boolean(), nullable=False),
        sa.Column("enforcement_mode", sa.String(16), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activated_by_user_id", sa.Uuid()),
        sa.Column("activated_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["identity.organizations.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "definition_id"],
            [
                "oltp.governance_policy_definitions.organization_id",
                "oltp.governance_policy_definitions.id",
            ],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "definition_id", "version_id"],
            [
                "oltp.governance_policy_versions.organization_id",
                "oltp.governance_policy_versions.definition_id",
                "oltp.governance_policy_versions.id",
            ],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["oltp.projects.organization_id", "oltp.projects.id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "scope IN ('ORGANIZATION','PROJECT','ENVIRONMENT','COMPONENT')",
            name="ck_governance_policy_assignment_scope",
        ),
        sa.CheckConstraint(
            "enforcement_mode IN ('SHADOW','ENFORCING')",
            name="ck_governance_policy_assignment_mode",
        ),
        sa.CheckConstraint(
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
        schema="oltp",
    )
    op.create_index(
        "ix_governance_policy_assignment_resolution",
        "governance_policy_assignments",
        ["organization_id", "project_id", "environment", "component_id"],
        schema="oltp",
    )
    op.create_index(
        "uq_governance_policy_assignment_scope",
        "governance_policy_assignments",
        [
            "organization_id",
            "definition_id",
            "scope",
            "project_id",
            "environment",
            "component_id",
        ],
        unique=True,
        schema="oltp",
        postgresql_nulls_not_distinct=True,
    )
    op.create_table(
        "governance_policy_evaluations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", sa.String(64), nullable=False),
        sa.Column("subject_id", sa.String(255), nullable=False),
        sa.Column("project_id", sa.String(36)),
        sa.Column("environment", sa.String(64)),
        sa.Column("component_id", sa.String(36)),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("enforced_decision", sa.String(32)),
        sa.Column("resolved_policy_hash", sa.String(64), nullable=False),
        sa.Column("resolved_policies", sa.JSON(), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("evidence_references", sa.JSON(), nullable=False),
        sa.Column("evaluated_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision IN ('PASS','FAIL','EXCEPTION_REQUIRED','UNAVAILABLE')",
            name="ck_governance_policy_evaluation_decision",
        ),
        sa.CheckConstraint(
            "enforced_decision IS NULL OR enforced_decision IN "
            "('PASS','FAIL','EXCEPTION_REQUIRED','UNAVAILABLE')",
            name="ck_governance_policy_enforced_decision",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["identity.organizations.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["oltp.projects.organization_id", "oltp.projects.id"],
            ondelete="CASCADE",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_evaluations_subject",
        "governance_policy_evaluations",
        ["organization_id", "subject_type", "subject_id", "evaluated_at"],
        schema="oltp",
    )
    op.create_index(
        "ix_governance_evaluations_scope",
        "governance_policy_evaluations",
        [
            "organization_id",
            "project_id",
            "environment",
            "component_id",
            "evaluated_at",
        ],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_table("governance_policy_evaluations", schema="oltp")
    op.drop_table("governance_policy_assignments", schema="oltp")
    op.drop_table("governance_policy_versions", schema="oltp")
    op.drop_table("governance_policy_definitions", schema="oltp")
