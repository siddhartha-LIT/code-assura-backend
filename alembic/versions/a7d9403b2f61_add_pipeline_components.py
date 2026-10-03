"""add pipeline components

Revision ID: a7d9403b2f61
Revises: 04254e381811
Create Date: 2026-10-01
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a7d9403b2f61"
down_revision: str | Sequence[str] | None = "04254e381811"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pipeline_components",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("pipeline_id", sa.String(length=36), nullable=False),
        sa.Column("component", sa.String(length=50), nullable=False),
        sa.Column("language", sa.String(length=50), nullable=False),
        sa.Column("framework", sa.String(length=100), nullable=False),
        sa.Column("artifact_type", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["pipeline_id"], ["oltp.pipelines.id"]),
        sa.PrimaryKeyConstraint("id"),
        schema="oltp",
    )
    op.create_index(
        "ix_oltp_pipeline_components_pipeline_id",
        "pipeline_components",
        ["pipeline_id"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_oltp_pipeline_components_pipeline_id",
        table_name="pipeline_components",
        schema="oltp",
    )
    op.drop_table("pipeline_components", schema="oltp")
