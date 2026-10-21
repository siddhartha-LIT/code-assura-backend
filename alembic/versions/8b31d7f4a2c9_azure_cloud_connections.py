"""organization-scoped Azure cloud connections

Revision ID: 8b31d7f4a2c9
Revises: 2d7f9a4c6b81
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "8b31d7f4a2c9"
down_revision: str | Sequence[str] | None = "2d7f9a4c6b81"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INTEGRATIONS_SCHEMA = "integrations"
IDENTITY_SCHEMA = "identity"


def upgrade() -> None:
    op.execute(sa.schema.CreateSchema(INTEGRATIONS_SCHEMA, if_not_exists=True))
    op.create_table(
        "azure_connections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=True),
        sa.Column("authentication_method", sa.String(length=32), nullable=False),
        sa.Column("default_subscription_id", sa.String(length=64), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="unvalidated",
            nullable=False,
        ),
        sa.Column("last_validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("last_error_message", sa.String(length=500), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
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
            "authentication_method IN "
            "('managed_identity', 'workload_identity', 'azure_cli')",
            name="ck_azure_connections_authentication_method",
        ),
        sa.CheckConstraint(
            "status IN ('unvalidated', 'connected', 'error')",
            name="ck_azure_connections_status",
        ),
        sa.CheckConstraint(
            "authentication_method = 'azure_cli' OR client_id IS NOT NULL",
            name="ck_azure_connections_client_id_required",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            [f"{IDENTITY_SCHEMA}.organizations.id"],
            name="fk_azure_connections_organization_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            [f"{IDENTITY_SCHEMA}.users.id"],
            name="fk_azure_connections_created_by_user_id",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            "name",
            name="uq_azure_connections_organization_name",
        ),
        schema=INTEGRATIONS_SCHEMA,
    )
    op.create_index(
        "ix_azure_connections_organization_status",
        "azure_connections",
        ["organization_id", "status"],
        unique=False,
        schema=INTEGRATIONS_SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_azure_connections_organization_status",
        table_name="azure_connections",
        schema=INTEGRATIONS_SCHEMA,
    )
    op.drop_table("azure_connections", schema=INTEGRATIONS_SCHEMA)
