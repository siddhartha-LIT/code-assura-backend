"""Persist tenant-scoped SHADOW compliance framework selections."""

import sqlalchemy as sa

from alembic import op

revision: str = "c2e5f901a734"
down_revision: str | None = "b1d4a678c291"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "governance_compliance_framework_selections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("framework_key", sa.String(32), nullable=False),
        sa.Column("catalog_version", sa.String(32), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("project_id", sa.String(36)),
        sa.Column("environment", sa.String(64)),
        sa.Column("component_id", sa.String(36)),
        sa.Column("policy_keys", sa.JSON(), nullable=False),
        sa.Column("enforcement_mode", sa.String(16), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["identity.organizations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["oltp.projects.organization_id", "oltp.projects.id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "scope IN ('ORGANIZATION','PROJECT','ENVIRONMENT','COMPONENT')",
            name="ck_governance_framework_selection_scope",
        ),
        sa.CheckConstraint(
            "enforcement_mode = 'SHADOW'",
            name="ck_governance_framework_selection_shadow",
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
            name="ck_governance_framework_selection_scope_fields",
        ),
        schema="oltp",
    )
    op.create_index(
        "uq_governance_framework_selection_scope",
        "governance_compliance_framework_selections",
        [
            "organization_id",
            "framework_key",
            "scope",
            "project_id",
            "environment",
            "component_id",
        ],
        unique=True,
        schema="oltp",
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_governance_framework_selection_scope",
        "governance_compliance_framework_selections",
        ["organization_id", "project_id", "environment", "component_id"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_governance_framework_selection_scope",
        table_name="governance_compliance_framework_selections",
        schema="oltp",
    )
    op.drop_index(
        "uq_governance_framework_selection_scope",
        table_name="governance_compliance_framework_selections",
        schema="oltp",
    )
    op.drop_table("governance_compliance_framework_selections", schema="oltp")
