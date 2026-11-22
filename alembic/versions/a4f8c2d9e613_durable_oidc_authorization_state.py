"""Persist short-lived OIDC authorization state across application replicas."""

import sqlalchemy as sa

from alembic import op

revision: str = "a4f8c2d9e613"
down_revision: str | None = "c2e5f901a734"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "oidc_authorization_requests",
        sa.Column("state_digest", sa.String(64), primary_key=True),
        sa.Column("nonce", sa.String(128), nullable=False),
        sa.Column("code_verifier", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "expires_at > created_at",
            name="ck_oidc_authorization_requests_expiry_after_creation",
        ),
        schema="identity",
    )
    op.create_index(
        "ix_oidc_authorization_requests_expires",
        "oidc_authorization_requests",
        ["expires_at"],
        schema="identity",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_oidc_authorization_requests_expires",
        table_name="oidc_authorization_requests",
        schema="identity",
    )
    op.drop_table("oidc_authorization_requests", schema="identity")
