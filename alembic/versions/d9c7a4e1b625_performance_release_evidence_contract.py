"""Bind performance evidence to immutable release subjects."""

import sqlalchemy as sa

from alembic import op

revision: str = "d9c7a4e1b625"
down_revision: str | None = "a4f8c2d9e613"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for column in (
        sa.Column("release_bundle_id", sa.Uuid(), nullable=True),
        sa.Column("component_id", sa.Uuid(), nullable=True),
        sa.Column("environment", sa.String(64), nullable=True),
        sa.Column("artifact_digest", sa.String(64), nullable=True),
    ):
        op.add_column("performance_executions", column, schema="oltp")
    op.create_check_constraint(
        "ck_performance_execution_binding_complete",
        "performance_executions",
        "(release_bundle_id IS NULL AND component_id IS NULL AND environment IS NULL "
        "AND artifact_digest IS NULL) OR "
        "(release_bundle_id IS NOT NULL AND component_id IS NOT NULL "
        "AND environment IS NOT NULL AND artifact_digest IS NOT NULL)",
        schema="oltp",
    )
    op.create_check_constraint(
        "ck_performance_execution_digest_sha256",
        "performance_executions",
        "artifact_digest IS NULL OR artifact_digest ~ '^[0-9a-f]{64}$'",
        schema="oltp",
    )
    op.create_index(
        "ix_performance_executions_release_evidence",
        "performance_executions",
        ["organization_id", "project_id", "release_bundle_id", "component_id",
         "environment", "artifact_digest", "created_at"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_performance_executions_release_evidence",
        table_name="performance_executions",
        schema="oltp",
    )
    for constraint in (
        "ck_performance_execution_digest_sha256",
        "ck_performance_execution_binding_complete",
    ):
        op.drop_constraint(
            constraint, "performance_executions", schema="oltp", type_="check"
        )
    for column in (
        "artifact_digest", "environment", "component_id", "release_bundle_id"
    ):
        op.drop_column("performance_executions", column, schema="oltp")
