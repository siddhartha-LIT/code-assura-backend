"""Add shared, expiring authentication throttle buckets."""

import sqlalchemy as sa

from alembic import op

revision: str = "e4b9a62f013d"
down_revision: str | None = "b7e4c1d9a620"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auth_throttle_buckets",
        sa.Column("bucket_key", sa.String(length=64), primary_key=True),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("request_count > 0", name="ck_auth_throttle_count_positive"),
        sa.CheckConstraint(
            "window_expires_at > window_started_at",
            name="ck_auth_throttle_window_valid",
        ),
        schema="identity",
    )
    op.create_index(
        "ix_auth_throttle_expires",
        "auth_throttle_buckets",
        ["window_expires_at"],
        schema="identity",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_auth_throttle_expires",
        table_name="auth_throttle_buckets",
        schema="identity",
    )
    op.drop_table("auth_throttle_buckets", schema="identity")
