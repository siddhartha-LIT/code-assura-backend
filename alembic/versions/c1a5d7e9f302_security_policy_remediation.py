"""Persist security policies, gate outcomes, remediation state and audit history."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c1a5d7e9f302"
down_revision: str | None = "b9e4f6a8c203"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for _name, column in (
        ("assigned_to", sa.Column("assigned_to", sa.String(255))),
        ("acknowledged_at", sa.Column("acknowledged_at", sa.DateTime(timezone=True))),
        ("exception_reason", sa.Column("exception_reason", sa.Text())),
        (
            "exception_expires_at",
            sa.Column("exception_expires_at", sa.DateTime(timezone=True)),
        ),
    ):
        op.add_column("security_findings", column, schema="oltp")
    op.create_table(
        "security_policy_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "pipeline_id",
            sa.String(36),
            sa.ForeignKey("oltp.pipelines.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "pipeline_id", "version", name="uq_security_policy_version"
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_security_policy_versions_pipeline_id",
        "security_policy_versions",
        ["pipeline_id"],
        schema="oltp",
    )
    op.create_table(
        "security_gate_outcomes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("oltp.pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "pipeline_id",
            sa.String(36),
            sa.ForeignKey("oltp.pipelines.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "policy_version_id",
            sa.String(36),
            sa.ForeignKey("oltp.security_policy_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("gate", sa.String(255), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "gate", name="uq_security_gate_outcome"),
        schema="oltp",
    )
    op.create_index(
        "ix_security_gate_outcomes_run_id",
        "security_gate_outcomes",
        ["run_id"],
        schema="oltp",
    )
    op.create_index(
        "ix_security_gate_outcomes_pipeline_id",
        "security_gate_outcomes",
        ["pipeline_id"],
        schema="oltp",
    )
    op.create_table(
        "security_finding_audit_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "finding_id",
            sa.String(36),
            sa.ForeignKey("oltp.security_findings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "pipeline_id",
            sa.String(36),
            sa.ForeignKey("oltp.pipelines.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        schema="oltp",
    )
    op.create_index(
        "ix_security_finding_audit_events_finding_id",
        "security_finding_audit_events",
        ["finding_id"],
        schema="oltp",
    )
    op.create_index(
        "ix_security_finding_audit_events_pipeline_id",
        "security_finding_audit_events",
        ["pipeline_id"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_table("security_finding_audit_events", schema="oltp")
    op.drop_table("security_gate_outcomes", schema="oltp")
    op.drop_table("security_policy_versions", schema="oltp")
    for name in (
        "exception_expires_at",
        "exception_reason",
        "acknowledged_at",
        "assigned_to",
    ):
        op.drop_column("security_findings", name, schema="oltp")
