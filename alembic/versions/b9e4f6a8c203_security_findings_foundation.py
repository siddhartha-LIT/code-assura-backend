"""Persist normalized security findings and scan executions."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b9e4f6a8c203"
down_revision: str | None = "a8d3e5f719c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "security_findings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "pipeline_id",
            sa.String(36),
            sa.ForeignKey("oltp.pipelines.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("scanner", sa.String(32), nullable=False),
        sa.Column("rule", sa.String(512), nullable=False),
        sa.Column("title", sa.String(1024), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("source_location", sa.String(2048), nullable=False),
        sa.Column("vulnerability_id", sa.String(255)),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("recommended_action", sa.Text(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="OPEN"),
        sa.UniqueConstraint(
            "pipeline_id", "fingerprint", name="uq_security_finding_fingerprint"
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_security_findings_pipeline_id",
        "security_findings",
        ["pipeline_id"],
        schema="oltp",
    )
    op.create_table(
        "security_scan_runs",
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
        sa.Column("scanner", sa.String(32), nullable=False),
        sa.Column("step_definition_id", sa.String(255), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("findings_count", sa.Integer(), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.UniqueConstraint(
            "run_id", "step_definition_id", name="uq_security_scan_run_step"
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_security_scan_runs_run_id", "security_scan_runs", ["run_id"], schema="oltp"
    )
    op.create_index(
        "ix_security_scan_runs_pipeline_id",
        "security_scan_runs",
        ["pipeline_id"],
        schema="oltp",
    )
    op.create_table(
        "security_finding_occurrences",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "finding_id",
            sa.String(36),
            sa.ForeignKey("oltp.security_findings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("oltp.pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("step_definition_id", sa.String(255), nullable=False),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "finding_id",
            "run_id",
            "step_definition_id",
            name="uq_security_finding_occurrence",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_security_finding_occurrences_finding_id",
        "security_finding_occurrences",
        ["finding_id"],
        schema="oltp",
    )
    op.create_index(
        "ix_security_finding_occurrences_run_id",
        "security_finding_occurrences",
        ["run_id"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_table("security_finding_occurrences", schema="oltp")
    op.drop_table("security_scan_runs", schema="oltp")
    op.drop_table("security_findings", schema="oltp")
