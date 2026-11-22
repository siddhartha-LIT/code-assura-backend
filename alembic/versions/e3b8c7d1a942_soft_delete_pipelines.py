"""Preserve pipeline history while allowing pipelines to be removed from active use."""

import sqlalchemy as sa

from alembic import op

revision: str = "e3b8c7d1a942"
down_revision: str | None = "d9c7a4e1b625"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pipelines",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        schema="oltp",
    )
    op.create_index(
        "ix_pipelines_deleted_at",
        "pipelines",
        ["deleted_at"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_pipelines_deleted_at",
        table_name="pipelines",
        schema="oltp",
    )
    op.drop_column("pipelines", "deleted_at", schema="oltp")
