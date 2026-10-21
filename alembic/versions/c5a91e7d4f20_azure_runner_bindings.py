"""organization-scoped Azure runner bindings

Revision ID: c5a91e7d4f20
Revises: 7f6a3c2e9d14
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c5a91e7d4f20"
down_revision: str | Sequence[str] | None = "7f6a3c2e9d14"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INTEGRATIONS = "integrations"
IDENTITY = "identity"


def upgrade() -> None:
    op.create_table(
        "azure_runner_bindings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.String(length=64), nullable=False),
        sa.Column("resource_group_name", sa.String(length=90), nullable=False),
        sa.Column(
            "container_apps_environment_resource_id",
            sa.String(length=1024),
            nullable=False,
        ),
        sa.Column(
            "container_apps_job_resource_id",
            sa.String(length=1024),
            nullable=False,
        ),
        sa.Column("acr_registry_resource_id", sa.String(length=1024), nullable=False),
        sa.Column("acr_task_resource_id", sa.String(length=1024), nullable=False),
        sa.Column("blob_container_resource_id", sa.String(length=1024), nullable=False),
        sa.Column(
            "control_plane_identity_resource_id",
            sa.String(length=1024),
            nullable=False,
        ),
        sa.Column(
            "workload_identity_resource_id",
            sa.String(length=1024),
            nullable=False,
        ),
        sa.Column("runner_image", sa.String(length=1024), nullable=False),
        sa.Column("cpu_millis", sa.Integer(), nullable=False),
        sa.Column("memory_mib", sa.Integer(), nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("allowed_resource_ids", sa.JSON(), nullable=False),
        sa.Column(
            "execution_enabled",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("updated_by_user_id", sa.Uuid(), nullable=True),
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
            "execution_enabled = false",
            name="ck_runner_bindings_execution_disabled",
        ),
        sa.CheckConstraint(
            "cpu_millis BETWEEN 250 AND 4000",
            name="ck_runner_bindings_cpu_limit",
        ),
        sa.CheckConstraint(
            "memory_mib BETWEEN 256 AND 8192",
            name="ck_runner_bindings_memory_limit",
        ),
        sa.CheckConstraint(
            "timeout_seconds BETWEEN 60 AND 3600",
            name="ck_runner_bindings_timeout_limit",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            [f"{IDENTITY}.organizations.id"],
            name="fk_runner_bindings_organization",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            [
                f"{INTEGRATIONS}.azure_connections.organization_id",
                f"{INTEGRATIONS}.azure_connections.id",
            ],
            name="fk_runner_bindings_organization_connection",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            [f"{IDENTITY}.users.id"],
            name="fk_runner_bindings_created_by_user",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            [f"{IDENTITY}.users.id"],
            name="fk_runner_bindings_updated_by_user",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            name="uq_azure_runner_bindings_organization",
        ),
        schema=INTEGRATIONS,
    )
    op.create_index(
        "ix_runner_bindings_connection",
        "azure_runner_bindings",
        ["organization_id", "connection_id"],
        unique=False,
        schema=INTEGRATIONS,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_runner_bindings_connection",
        table_name="azure_runner_bindings",
        schema=INTEGRATIONS,
    )
    op.drop_table("azure_runner_bindings", schema=INTEGRATIONS)
