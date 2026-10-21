"""identity and tenancy database foundation

Revision ID: 2d7f9a4c6b81
Revises: f4c9a1e27b63
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "2d7f9a4c6b81"
down_revision: str | Sequence[str] | None = "f4c9a1e27b63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IDENTITY_SCHEMA = "identity"


def upgrade() -> None:
    op.execute(sa.schema.CreateSchema(IDENTITY_SCHEMA, if_not_exists=True))

    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="active", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'archived')",
            name="ck_organizations_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug", name="uq_organizations_slug"),
        schema=IDENTITY_SCHEMA,
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("oidc_issuer", sa.String(length=1024), nullable=False),
        sa.Column("oidc_subject", sa.String(length=255), nullable=False),
        sa.Column("normalized_email", sa.String(length=320), nullable=True),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column(
            "status", sa.String(length=20), server_default="active", nullable=False
        ),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "octet_length(oidc_issuer) + octet_length(oidc_subject) <= 2000",
            name="ck_users_oidc_identity_bytes",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'disabled', 'deleted')", name="ck_users_status"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "oidc_issuer", "oidc_subject", name="uq_users_oidc_identity"
        ),
        schema=IDENTITY_SCHEMA,
    )
    op.create_index(
        "ix_users_normalized_email",
        "users",
        ["normalized_email"],
        schema=IDENTITY_SCHEMA,
    )

    op.create_table(
        "organization_memberships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=40), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="invited", nullable=False
        ),
        sa.Column("invited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('organization_owner', 'platform_admin', 'devops_engineer', "
            "'developer', 'security_engineer', 'auditor', 'approver')",
            name="ck_memberships_role",
        ),
        sa.CheckConstraint(
            "status IN ('invited', 'active', 'suspended', 'revoked')",
            name="ck_memberships_status",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["identity.organizations.id"],
            name="fk_memberships_organization_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["identity.users.id"],
            name="fk_memberships_user_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "user_id", name="uq_memberships_organization_user"
        ),
        sa.UniqueConstraint(
            "id",
            "user_id",
            "organization_id",
            name="uq_memberships_session_identity",
        ),
        schema=IDENTITY_SCHEMA,
    )
    op.create_index(
        "ix_memberships_user_status",
        "organization_memberships",
        ["user_id", "status"],
        schema=IDENTITY_SCHEMA,
    )

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_token_digest", sa.String(length=128), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("csrf_digest", sa.String(length=128), nullable=False),
        sa.Column("provider_token_envelope_ciphertext", sa.Text(), nullable=True),
        sa.Column("client_metadata", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "expires_at > created_at", name="ck_auth_sessions_expiry_after_creation"
        ),
        sa.ForeignKeyConstraint(
            ["membership_id", "user_id", "organization_id"],
            [
                "identity.organization_memberships.id",
                "identity.organization_memberships.user_id",
                "identity.organization_memberships.organization_id",
            ],
            name="fk_auth_sessions_membership_identity",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "session_token_digest", name="uq_auth_sessions_session_token_digest"
        ),
        schema=IDENTITY_SCHEMA,
    )
    op.create_index(
        "ix_auth_sessions_user_expires",
        "auth_sessions",
        ["user_id", "expires_at"],
        schema=IDENTITY_SCHEMA,
    )
    op.create_index(
        "ix_auth_sessions_organization_expires",
        "auth_sessions",
        ["organization_id", "expires_at"],
        schema=IDENTITY_SCHEMA,
    )

    op.create_table(
        "service_principals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="active", nullable=False
        ),
        sa.Column("credential_digest", sa.String(length=128), nullable=True),
        sa.Column("workload_issuer", sa.String(length=1024), nullable=True),
        sa.Column("workload_subject", sa.String(length=255), nullable=True),
        sa.Column("allowed_scopes", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'disabled', 'revoked')",
            name="ck_service_principals_status",
        ),
        sa.CheckConstraint(
            "((workload_issuer IS NULL) = (workload_subject IS NULL))",
            name="ck_service_principals_workload_identity_pair",
        ),
        sa.CheckConstraint(
            "credential_digest IS NOT NULL OR workload_issuer IS NOT NULL",
            name="ck_service_principals_auth_method",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["identity.organizations.id"],
            name="fk_service_principals_organization_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "name", name="uq_service_principals_organization_name"
        ),
        sa.UniqueConstraint(
            "id",
            "organization_id",
            name="uq_service_principals_audit_identity",
        ),
        schema=IDENTITY_SCHEMA,
    )
    op.create_index(
        "ix_service_principals_organization_id",
        "service_principals",
        ["organization_id"],
        schema=IDENTITY_SCHEMA,
    )
    op.create_index(
        "uq_service_principals_workload_identity",
        "service_principals",
        ["workload_issuer", "workload_subject"],
        unique=True,
        schema=IDENTITY_SCHEMA,
        postgresql_where=sa.text(
            "workload_issuer IS NOT NULL AND workload_subject IS NOT NULL"
        ),
    )

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("actor_type", sa.String(length=20), nullable=False),
        sa.Column("actor_membership_id", sa.Uuid(), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("actor_service_principal_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=255), nullable=False),
        sa.Column("resource_type", sa.String(length=100), nullable=False),
        sa.Column("resource_id", sa.String(length=255), nullable=True),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("sanitized_metadata", sa.JSON(), nullable=False),
        sa.Column("correlation_id", sa.String(length=255), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "actor_type IN ('user', 'service', 'webhook', 'system')",
            name="ck_audit_events_actor_type",
        ),
        sa.CheckConstraint(
            "decision IN ('allowed', 'denied', 'error')",
            name="ck_audit_events_decision",
        ),
        sa.CheckConstraint(
            "(actor_type = 'user' AND actor_membership_id IS NOT NULL AND "
            "actor_user_id IS NOT NULL AND actor_service_principal_id IS NULL) OR "
            "(actor_type IN ('service', 'webhook') AND actor_membership_id IS NULL "
            "AND actor_user_id IS NULL AND actor_service_principal_id IS NOT NULL) OR "
            "(actor_type = 'system' AND actor_membership_id IS NULL AND "
            "actor_user_id IS NULL AND actor_service_principal_id IS NULL)",
            name="ck_audit_events_actor_reference",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["identity.organizations.id"],
            name="fk_audit_events_organization_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_membership_id", "actor_user_id", "organization_id"],
            [
                "identity.organization_memberships.id",
                "identity.organization_memberships.user_id",
                "identity.organization_memberships.organization_id",
            ],
            name="fk_audit_events_user_membership_identity",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_service_principal_id", "organization_id"],
            [
                "identity.service_principals.id",
                "identity.service_principals.organization_id",
            ],
            name="fk_audit_events_service_identity",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema=IDENTITY_SCHEMA,
    )
    op.create_index(
        "ix_audit_events_organization_time",
        "audit_events",
        ["organization_id", "occurred_at"],
        schema=IDENTITY_SCHEMA,
    )
    op.create_index(
        "ix_audit_events_resource",
        "audit_events",
        ["organization_id", "resource_type", "resource_id"],
        schema=IDENTITY_SCHEMA,
    )
    op.create_index(
        "ix_audit_events_correlation_id",
        "audit_events",
        ["correlation_id"],
        schema=IDENTITY_SCHEMA,
    )

    op.add_column(
        "projects",
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        schema="oltp",
    )
    op.create_foreign_key(
        "fk_projects_organization_id",
        "projects",
        "organizations",
        ["organization_id"],
        ["id"],
        source_schema="oltp",
        referent_schema=IDENTITY_SCHEMA,
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_projects_organization_id",
        "projects",
        ["organization_id"],
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_index("ix_projects_organization_id", table_name="projects", schema="oltp")
    op.drop_constraint(
        "fk_projects_organization_id", "projects", schema="oltp", type_="foreignkey"
    )
    op.drop_column("projects", "organization_id", schema="oltp")

    op.drop_index(
        "ix_audit_events_correlation_id",
        table_name="audit_events",
        schema=IDENTITY_SCHEMA,
    )
    op.drop_index(
        "ix_audit_events_resource", table_name="audit_events", schema=IDENTITY_SCHEMA
    )
    op.drop_index(
        "ix_audit_events_organization_time",
        table_name="audit_events",
        schema=IDENTITY_SCHEMA,
    )
    op.drop_table("audit_events", schema=IDENTITY_SCHEMA)
    op.drop_index(
        "uq_service_principals_workload_identity",
        table_name="service_principals",
        schema=IDENTITY_SCHEMA,
    )
    op.drop_index(
        "ix_service_principals_organization_id",
        table_name="service_principals",
        schema=IDENTITY_SCHEMA,
    )
    op.drop_table("service_principals", schema=IDENTITY_SCHEMA)
    op.drop_index(
        "ix_auth_sessions_organization_expires",
        table_name="auth_sessions",
        schema=IDENTITY_SCHEMA,
    )
    op.drop_index(
        "ix_auth_sessions_user_expires",
        table_name="auth_sessions",
        schema=IDENTITY_SCHEMA,
    )
    op.drop_table("auth_sessions", schema=IDENTITY_SCHEMA)
    op.drop_index(
        "ix_memberships_user_status",
        table_name="organization_memberships",
        schema=IDENTITY_SCHEMA,
    )
    op.drop_table("organization_memberships", schema=IDENTITY_SCHEMA)
    op.drop_index(
        "ix_users_normalized_email", table_name="users", schema=IDENTITY_SCHEMA
    )
    op.drop_table("users", schema=IDENTITY_SCHEMA)
    op.drop_table("organizations", schema=IDENTITY_SCHEMA)
    op.execute(sa.schema.DropSchema(IDENTITY_SCHEMA, if_exists=True))
