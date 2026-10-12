"""add repository context to pipeline runs

Revision ID: 7d61c8a9452e
Revises: c61d9a2f4b80
Create Date: 2026-10-07
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "7d61c8a9452e"
down_revision: str | Sequence[str] | None = "c61d9a2f4b80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pipeline_runs",
        sa.Column("repository_id", sa.Uuid(), nullable=True),
        schema="oltp",
    )
    op.create_foreign_key(
        "fk_pipeline_runs_repository_id",
        "pipeline_runs",
        "repositories",
        ["repository_id"],
        ["id"],
        source_schema="oltp",
        referent_schema="scm",
    )
    op.add_column(
        "pipeline_runs",
        sa.Column("commit_author", sa.String(length=255), nullable=True),
        schema="oltp",
    )
    op.add_column(
        "pipeline_runs",
        sa.Column("commit_message", sa.Text(), nullable=True),
        schema="oltp",
    )
    op.add_column(
        "pipeline_runs",
        sa.Column("commit_timestamp", sa.DateTime(timezone=True), nullable=True),
        schema="oltp",
    )
    op.add_column(
        "pipeline_runs",
        sa.Column("pull_request_number", sa.Integer(), nullable=True),
        schema="oltp",
    )
    op.add_column(
        "pipeline_runs",
        sa.Column(
            "runtime_outputs",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'::json"),
        ),
        schema="oltp",
    )
    for table in ("pipeline_runs", "stage_runs"):
        op.add_column(
            table,
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            schema="oltp",
        )
        op.add_column(
            table,
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            schema="oltp",
        )
    op.create_table(
        "github_webhook_deliveries",
        sa.Column("delivery_key", sa.String(length=512), nullable=False),
        sa.Column("pipeline_id", sa.String(length=36), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["pipeline_id"], ["oltp.pipelines.id"]),
        sa.PrimaryKeyConstraint("delivery_key"),
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_table("github_webhook_deliveries", schema="oltp")
    op.drop_column("stage_runs", "finished_at", schema="oltp")
    op.drop_column("stage_runs", "started_at", schema="oltp")
    op.drop_column("pipeline_runs", "finished_at", schema="oltp")
    op.drop_column("pipeline_runs", "started_at", schema="oltp")
    op.drop_column("pipeline_runs", "runtime_outputs", schema="oltp")
    op.drop_column("pipeline_runs", "pull_request_number", schema="oltp")
    op.drop_column("pipeline_runs", "commit_timestamp", schema="oltp")
    op.drop_column("pipeline_runs", "commit_message", schema="oltp")
    op.drop_column("pipeline_runs", "commit_author", schema="oltp")
    op.drop_constraint(
        "fk_pipeline_runs_repository_id",
        "pipeline_runs",
        schema="oltp",
        type_="foreignkey",
    )
    op.drop_column("pipeline_runs", "repository_id", schema="oltp")
