"""Persist per-pipeline run, log, and artifact retention policy."""

import sqlalchemy as sa

from alembic import op

revision: str = "f6a9d2c4e751"
down_revision: str | None = "e3b8c7d1a942"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = (
        sa.Column(
            "retention_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "retention_keep_days",
            sa.Integer(),
            nullable=False,
            server_default="90",
        ),
        sa.Column(
            "retention_keep_last_runs",
            sa.Integer(),
            nullable=False,
            server_default="100",
        ),
        sa.Column(
            "retention_log_days",
            sa.Integer(),
            nullable=False,
            server_default="30",
        ),
        sa.Column(
            "retention_artifact_days",
            sa.Integer(),
            nullable=False,
            server_default="14",
        ),
    )
    for column in columns:
        op.add_column("pipelines", column, schema="oltp")


def downgrade() -> None:
    for name in (
        "retention_artifact_days",
        "retention_log_days",
        "retention_keep_last_runs",
        "retention_keep_days",
        "retention_enabled",
    ):
        op.drop_column("pipelines", name, schema="oltp")
