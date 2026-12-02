"""Persist restricted verified identities before workspace selection."""

import sqlalchemy as sa

from alembic import op

revision = "c3b8e1a5f902"
down_revision = "a9e1c7b2d640"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pending_identity_sessions",
        sa.Column("token_digest", sa.String(64), primary_key=True),
        sa.Column("issuer", sa.String(1024), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320)),
        sa.Column("display_name", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "expires_at > created_at", name="ck_pending_identity_expiry"
        ),
        schema="identity",
    )
    op.create_index(
        "ix_pending_identity_expires",
        "pending_identity_sessions",
        ["expires_at"],
        schema="identity",
    )
    op.create_table(
        "identity_claims",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("identity.organizations.id"),
            nullable=False,
        ),
        sa.Column("issuer", sa.String(1024), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320)),
        sa.Column("display_name", sa.String(255)),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_identity_claim_status",
        ),
        schema="identity",
    )
    op.create_index(
        "ix_identity_claims_org_status",
        "identity_claims",
        ["organization_id", "status"],
        schema="identity",
    )
    op.create_index(
        "ix_identity_claims_identity",
        "identity_claims",
        ["issuer", "subject"],
        schema="identity",
    )
    op.create_index(
        "uq_identity_claims_pending",
        "identity_claims",
        ["organization_id", "issuer", "subject"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
        schema="identity",
    )


def downgrade() -> None:
    op.drop_index(
        "uq_identity_claims_pending", table_name="identity_claims", schema="identity"
    )
    op.drop_index(
        "ix_identity_claims_identity", table_name="identity_claims", schema="identity"
    )
    op.drop_index(
        "ix_identity_claims_org_status", table_name="identity_claims", schema="identity"
    )
    op.drop_table("identity_claims", schema="identity")
    op.drop_index(
        "ix_pending_identity_expires",
        table_name="pending_identity_sessions",
        schema="identity",
    )
    op.drop_table("pending_identity_sessions", schema="identity")
