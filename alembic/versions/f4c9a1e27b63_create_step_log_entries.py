"""create append-only step log entries

Revision ID: f4c9a1e27b63
Revises: d82f4c1ab690
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f4c9a1e27b63"
down_revision: str | Sequence[str] | None = "d82f4c1ab690"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pipeline_runs",
        sa.Column("log_sequence", sa.Integer(), nullable=False, server_default="0"),
        schema="oltp",
    )
    op.add_column(
        "pipeline_runs",
        sa.Column("log_bytes", sa.Integer(), nullable=False, server_default="0"),
        schema="oltp",
    )
    op.add_column(
        "step_runs",
        sa.Column("log_bytes", sa.Integer(), nullable=False, server_default="0"),
        schema="oltp",
    )
    op.create_table(
        "step_log_entries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("pipeline_run_id", sa.String(length=36), nullable=False),
        sa.Column("step_run_id", sa.String(length=36), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("run_sequence", sa.Integer(), nullable=False),
        sa.Column("stream", sa.String(length=10), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "stream IN ('stdout', 'stderr')", name="ck_step_log_entries_stream"
        ),
        sa.CheckConstraint(
            "sequence > 0 AND run_sequence > 0",
            name="ck_step_log_entries_positive_sequences",
        ),
        sa.CheckConstraint(
            "char_length(content) <= 65536",
            name="ck_step_log_entries_content_length",
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_run_id"], ["oltp.pipeline_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["step_run_id"], ["oltp.step_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="oltp",
    )
    op.create_index(
        "ix_step_log_entries_run_sequence",
        "step_log_entries",
        ["pipeline_run_id", "run_sequence"],
        unique=True,
        schema="oltp",
    )
    op.create_index(
        "ix_step_log_entries_step_sequence",
        "step_log_entries",
        ["step_run_id", "sequence"],
        unique=True,
        schema="oltp",
    )
    op.create_index(
        "ix_step_log_entries_run_step_cursor",
        "step_log_entries",
        ["pipeline_run_id", "step_run_id", "run_sequence"],
        unique=False,
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_step_log_entries_run_step_cursor",
        table_name="step_log_entries",
        schema="oltp",
    )
    op.drop_index(
        "ix_step_log_entries_run_sequence",
        table_name="step_log_entries",
        schema="oltp",
    )
    op.drop_index(
        "ix_step_log_entries_step_sequence",
        table_name="step_log_entries",
        schema="oltp",
    )
    op.drop_table("step_log_entries", schema="oltp")
    op.drop_column("step_runs", "log_bytes", schema="oltp")
    op.drop_column("pipeline_runs", "log_bytes", schema="oltp")
    op.drop_column("pipeline_runs", "log_sequence", schema="oltp")
