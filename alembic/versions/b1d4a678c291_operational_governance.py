"""Persist operational governance evidence and readiness snapshots."""

import sqlalchemy as sa

from alembic import op

revision: str = "b1d4a678c291"
down_revision: str | None = "f8b2e456a079"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "governance_operational_evidence",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("environment", sa.String(64), nullable=False),
        sa.Column("component_id", sa.String(36)),
        sa.Column("release_bundle_id", sa.String(36)),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(128), nullable=False),
        sa.Column("external_reference", sa.String(1024), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("evidence_hash", sa.String(64), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.CheckConstraint(
            "kind IN ('TRACEABILITY','SRE','INCIDENT','DR','FINOPS')",
            name="ck_governance_operational_evidence_kind",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_governance_operational_evidence_scope",
        "governance_operational_evidence",
        [
            "organization_id",
            "project_id",
            "environment",
            "component_id",
            "kind",
            "observed_at",
        ],
        schema="oltp",
    )
    op.create_table(
        "governance_operational_readiness_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("environment", sa.String(64), nullable=False),
        sa.Column("component_id", sa.String(36)),
        sa.Column("release_bundle_id", sa.String(36)),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("control_results", sa.JSON(), nullable=False),
        sa.Column("evidence_references", sa.JSON(), nullable=False),
        sa.Column("policy_hashes", sa.JSON(), nullable=False),
        sa.Column("blockers", sa.JSON(), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("shadow", sa.Boolean(), nullable=False),
        sa.Column("evaluated_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.CheckConstraint(
            "decision IN ('PASS','FAIL','EXCEPTION_REQUIRED','UNAVAILABLE')",
            name="ck_governance_operational_readiness_decision",
        ),
        schema="oltp",
    )
    op.create_index(
        "uq_governance_operational_readiness_version",
        "governance_operational_readiness_snapshots",
        [
            "organization_id",
            "project_id",
            "environment",
            "component_id",
            "release_bundle_id",
            "version",
        ],
        unique=True,
        schema="oltp",
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_governance_operational_readiness_scope",
        "governance_operational_readiness_snapshots",
        ["organization_id", "project_id", "environment", "evaluated_at"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_governance_operational_readiness_scope",
        table_name="governance_operational_readiness_snapshots",
        schema="oltp",
    )
    op.drop_index(
        "uq_governance_operational_readiness_version",
        table_name="governance_operational_readiness_snapshots",
        schema="oltp",
    )
    op.drop_table("governance_operational_readiness_snapshots", schema="oltp")
    op.drop_index(
        "ix_governance_operational_evidence_scope",
        table_name="governance_operational_evidence",
        schema="oltp",
    )
    op.drop_table("governance_operational_evidence", schema="oltp")
