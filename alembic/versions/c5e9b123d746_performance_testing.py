"""Durable performance test configurations and executions."""

import sqlalchemy as sa

from alembic import op

revision: str = "c5e9b123d746"
down_revision: str | None = "c4d8a012c635"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "performance_configurations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False),
        sa.Column("engine", sa.String(16), nullable=False),
        sa.Column("test_type", sa.String(32), nullable=False),
        sa.Column("target_url", sa.String(2048), nullable=False),
        sa.Column("script_path", sa.String(1024)),
        sa.Column("workload", sa.JSON(), nullable=False),
        sa.Column("thresholds", sa.JSON(), nullable=False),
        sa.Column("blocking", sa.Boolean(), nullable=False),
        sa.Column("approval_required", sa.Boolean(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["oltp.projects.organization_id", "oltp.projects.id"],
            ondelete="CASCADE",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_performance_configs_project_created",
        "performance_configurations",
        ["organization_id", "project_id", "created_at"],
        schema="oltp",
    )
    op.create_table(
        "performance_executions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("configuration_id", sa.Uuid(), nullable=False),
        sa.Column("configuration_snapshot", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("approved_by_user_id", sa.Uuid()),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("lease_owner", sa.String(255)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("threshold_results", sa.JSON(), nullable=False),
        sa.Column("stdout", sa.Text(), nullable=False),
        sa.Column("stderr", sa.Text(), nullable=False),
        sa.Column("failure_reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["configuration_id"],
            ["oltp.performance_configurations.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["oltp.projects.organization_id", "oltp.projects.id"],
            ondelete="CASCADE",
        ),
        schema="oltp",
    )
    op.create_index(
        "ix_performance_executions_claim",
        "performance_executions",
        ["status", "created_at"],
        schema="oltp",
    )
    op.create_index(
        "ix_performance_executions_project",
        "performance_executions",
        ["organization_id", "project_id", "created_at"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_table("performance_executions", schema="oltp")
    op.drop_table("performance_configurations", schema="oltp")
