"""Add expiring DEV-only password credentials.

Revision ID: b8f3c6d1a724
Revises: f2d6a8c4b917
"""

import sqlalchemy as sa

from alembic import op

revision = "b8f3c6d1a724"
down_revision = "f2d6a8c4b917"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "demo_password_credentials",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("normalized_username", sa.String(320), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_membership_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["membership_id", "user_id", "organization_id"],
            [
                "identity.organization_memberships.id",
                "identity.organization_memberships.user_id",
                "identity.organization_memberships.organization_id",
            ],
            name="fk_demo_credentials_membership_identity",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_membership_id"],
            ["identity.organization_memberships.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "normalized_username", name="uq_demo_credentials_username"
        ),
        sa.UniqueConstraint("membership_id", name="uq_demo_credentials_membership"),
        sa.CheckConstraint(
            "expires_at > created_at", name="ck_demo_credentials_expiry"
        ),
        schema="identity",
    )
    op.create_index(
        "ix_demo_credentials_expires",
        "demo_password_credentials",
        ["expires_at"],
        schema="identity",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_demo_credentials_expires",
        table_name="demo_password_credentials",
        schema="identity",
    )
    op.drop_table("demo_password_credentials", schema="identity")
