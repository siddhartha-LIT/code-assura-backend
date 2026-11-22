"""Persist versioned shadow release-readiness snapshots."""

import sqlalchemy as sa

from alembic import op

revision: str = "f8b2e456a079"
down_revision: str | None = "e7a1d345f968"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "governance_release_readiness_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("release_bundle_id", sa.String(36), nullable=False),
        sa.Column("target_environment", sa.String(64), nullable=False),
        sa.Column("component_id", sa.String(36)),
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
            name="ck_governance_readiness_decision",
        ),
        schema="oltp",
    )
    op.create_index(
        "uq_governance_readiness_version",
        "governance_release_readiness_snapshots",
        [
            "organization_id",
            "project_id",
            "release_bundle_id",
            "target_environment",
            "component_id",
            "version",
        ],
        unique=True,
        postgresql_nulls_not_distinct=True,
        schema="oltp",
    )
    op.create_index(
        "ix_governance_readiness_scope",
        "governance_release_readiness_snapshots",
        ["organization_id", "project_id", "target_environment", "evaluated_at"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_table("governance_release_readiness_snapshots", schema="oltp")
