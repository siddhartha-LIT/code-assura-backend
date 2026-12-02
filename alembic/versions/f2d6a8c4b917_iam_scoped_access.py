"""Add tenant-scoped teams, immutable custom roles, and expiring grants."""

import sqlalchemy as sa

from alembic import op

revision = "f2d6a8c4b917"
down_revision = "c3b8e1a5f902"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "teams",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("identity.organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "organization_id", "name", name="uq_teams_organization_name"
        ),
        sa.UniqueConstraint("id", "organization_id", name="uq_teams_identity"),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_teams_status"),
        schema="identity",
    )
    op.create_table(
        "team_memberships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("identity.users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.ForeignKeyConstraint(
            ["team_id", "organization_id"],
            ["identity.teams.id", "identity.teams.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("team_id", "user_id", name="uq_team_memberships_team_user"),
        sa.CheckConstraint(
            "status IN ('active', 'revoked')", name="ck_team_memberships_status"
        ),
        schema="identity",
    )
    op.create_index(
        "ix_team_memberships_user_org",
        "team_memberships",
        ["user_id", "organization_id"],
        schema="identity",
    )
    op.create_table(
        "role_definitions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("identity.organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("description", sa.String(255), nullable=False),
        sa.Column("permissions", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "organization_id", "key", name="uq_role_definitions_org_key"
        ),
        sa.UniqueConstraint(
            "id", "organization_id", name="uq_role_definitions_identity"
        ),
        sa.CheckConstraint(
            "status IN ('active', 'retired')", name="ck_role_definitions_status"
        ),
        schema="identity",
    )
    op.create_table(
        "access_grants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("identity.organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("identity.users.id", ondelete="RESTRICT"),
        ),
        sa.Column("team_id", sa.Uuid()),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36)),
        sa.Column("component_id", sa.String(36)),
        sa.Column("environment", sa.String(120)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "granted_by_membership_id",
            sa.Uuid(),
            sa.ForeignKey("identity.organization_memberships.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["team_id", "organization_id"],
            ["identity.teams.id", "identity.teams.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["role_id", "organization_id"],
            [
                "identity.role_definitions.id",
                "identity.role_definitions.organization_id",
            ],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "(user_id IS NOT NULL AND team_id IS NULL) OR "
            "(user_id IS NULL AND team_id IS NOT NULL)",
            name="ck_access_grants_one_subject",
        ),
        schema="identity",
    )
    op.create_index(
        "ix_access_grants_org_user",
        "access_grants",
        ["organization_id", "user_id"],
        schema="identity",
    )
    op.create_index(
        "ix_access_grants_org_team",
        "access_grants",
        ["organization_id", "team_id"],
        schema="identity",
    )
    op.create_index(
        "ix_access_grants_expiry", "access_grants", ["expires_at"], schema="identity"
    )


def downgrade() -> None:
    bind = op.get_bind()
    for name in ("access_grants", "team_memberships", "role_definitions", "teams"):
        if bind.scalar(sa.text(f"SELECT count(*) FROM identity.{name}")):
            raise RuntimeError(
                "IAM scoped-access tables contain records; "
                "export and review before downgrade"
            )
    op.drop_table("access_grants", schema="identity")
    op.drop_table("team_memberships", schema="identity")
    op.drop_table("role_definitions", schema="identity")
    op.drop_table("teams", schema="identity")
