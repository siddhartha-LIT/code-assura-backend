"""Add identity-bound single-use organization invitations."""

import sqlalchemy as sa

from alembic import op

revision = "a9e1c7b2d640"
down_revision = "e4b9a62f013d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "organization_invitations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("identity.organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("normalized_email", sa.String(320), nullable=False),
        sa.Column("bound_issuer", sa.String(1024), nullable=False),
        sa.Column("bound_subject", sa.String(255), nullable=False),
        sa.Column("role", sa.String(40), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("token_digest", sa.String(64), nullable=False),
        sa.Column(
            "invited_by_membership_id",
            sa.Uuid(),
            sa.ForeignKey("identity.organization_memberships.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "accepted_user_id",
            sa.Uuid(),
            sa.ForeignKey("identity.users.id", ondelete="RESTRICT"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')",
            name="ck_invitations_status",
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_invitations_expiry"),
        sa.UniqueConstraint("token_digest", name="uq_invitations_token_digest"),
        schema="identity",
    )
    op.create_index(
        "ix_invitations_org_status",
        "organization_invitations",
        ["organization_id", "status"],
        schema="identity",
    )
    op.create_index(
        "ix_invitations_expires",
        "organization_invitations",
        ["expires_at"],
        schema="identity",
    )
    op.create_index(
        "uq_invitations_pending_identity",
        "organization_invitations",
        ["organization_id", "bound_issuer", "bound_subject"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
        schema="identity",
    )


def downgrade() -> None:
    # Invitation/audit data must be retained or exported before a downgrade.
    op.drop_index(
        "uq_invitations_pending_identity",
        table_name="organization_invitations",
        schema="identity",
    )
    op.drop_index(
        "ix_invitations_expires",
        table_name="organization_invitations",
        schema="identity",
    )
    op.drop_index(
        "ix_invitations_org_status",
        table_name="organization_invitations",
        schema="identity",
    )
    op.drop_table("organization_invitations", schema="identity")
