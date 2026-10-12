"""add monotonic sequence for incremental step output

Revision ID: d82f4c1ab690
Revises: 31fa8c29b6e1
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d82f4c1ab690"
down_revision: str | Sequence[str] | None = "31fa8c29b6e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "step_runs",
        sa.Column("log_sequence", sa.Integer(), nullable=False, server_default="0"),
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_column("step_runs", "log_sequence", schema="oltp")
