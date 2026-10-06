"""add pipeline triggers

Revision ID: c61d9a2f4b80
Revises: f2a9d6b1c384
Create Date: 2026-10-06
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c61d9a2f4b80"
down_revision: str | Sequence[str] | None = "f2a9d6b1c384"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pipeline_triggers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("pipeline_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("trigger_type", sa.String(length=30), nullable=False),
        sa.Column("branch", sa.String(length=255), nullable=False),
        sa.Column("webhook_name", sa.String(length=255), nullable=False),
        sa.Column("webhook_url", sa.String(length=1024), nullable=False),
        sa.Column("encrypted_secret_token", sa.Text(), nullable=True),
        sa.Column("content_type", sa.String(length=255), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "trigger_type IN ('push', 'pull_request', 'webhook', 'manual', 'schedule')",
            name="pipeline_trigger_type",
        ),
        sa.ForeignKeyConstraint(["pipeline_id"], ["oltp.pipelines.id"]),
        sa.ForeignKeyConstraint(["repository_id"], ["scm.repositories.id"]),
        sa.PrimaryKeyConstraint("id"),
        schema="oltp",
    )
    op.create_index(
        "ix_pipeline_triggers_pipeline_created",
        "pipeline_triggers",
        ["pipeline_id", "created_at"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_pipeline_triggers_pipeline_created",
        table_name="pipeline_triggers",
        schema="oltp",
    )
    op.drop_table("pipeline_triggers", schema="oltp")