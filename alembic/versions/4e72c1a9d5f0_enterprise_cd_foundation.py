"""enterprise CD deployment targets and versioned configuration

Revision ID: 4e72c1a9d5f0
Revises: 8b31d7f4a2c9
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "4e72c1a9d5f0"
down_revision: str | Sequence[str] | None = "8b31d7f4a2c9"
branch_labels = None
depends_on = None
INTEGRATIONS = "integrations"
IDENTITY = "identity"
OLTP = "oltp"


def upgrade() -> None:
    op.create_table(
        "deployment_targets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("pipeline_id", sa.String(36), nullable=False),
        sa.Column("azure_connection_id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.String(64), nullable=False),
        sa.Column("resource_group", sa.String(255), nullable=False),
        sa.Column("acr_resource_id", sa.String(1024), nullable=False),
        sa.Column(
            "container_app_environment_resource_id", sa.String(1024), nullable=False
        ),
        sa.Column("container_app_resource_id", sa.String(1024), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=False),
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
            "environment IN ('dev')", name="ck_deployment_targets_environment"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            [f"{IDENTITY}.organizations.id"],
            name="fk_deployment_targets_organization",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            [f"{IDENTITY}.users.id"],
            name="fk_deployment_targets_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            [f"{OLTP}.projects.id"],
            name="fk_deployment_targets_project",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_id"],
            [f"{OLTP}.pipelines.id"],
            name="fk_deployment_targets_pipeline",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["azure_connection_id"],
            [f"{INTEGRATIONS}.azure_connections.id"],
            name="fk_deployment_targets_azure_connection",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            "pipeline_id",
            "environment",
            name="uq_deployment_targets_pipeline_environment",
        ),
        schema=INTEGRATIONS,
    )
    op.create_index(
        "ix_deployment_targets_organization_pipeline",
        "deployment_targets",
        ["organization_id", "pipeline_id"],
        schema=INTEGRATIONS,
    )
    op.create_table(
        "cd_configuration_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("pipeline_id", sa.String(36), nullable=False),
        sa.Column("deployment_target_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("strategy_key", sa.String(32), nullable=False),
        sa.Column("strategy_version", sa.Integer(), nullable=False),
        sa.Column("release_digest", sa.String(1024), nullable=True),
        sa.Column("migration_policy", sa.JSON(), nullable=True),
        sa.Column("health_policy", sa.JSON(), nullable=False),
        sa.Column("approval_policy", sa.JSON(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "environment IN ('dev')", name="ck_cd_configuration_environment"
        ),
        sa.CheckConstraint(
            "version > 0 AND strategy_version > 0",
            name="ck_cd_configuration_positive_versions",
        ),
        sa.CheckConstraint(
            "strategy_key IN ('single_revision', 'blue_green', 'canary')",
            name="ck_cd_configuration_strategy",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            [f"{IDENTITY}.organizations.id"],
            name="fk_cd_configuration_organization",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            [f"{IDENTITY}.users.id"],
            name="fk_cd_configuration_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_id"],
            [f"{OLTP}.pipelines.id"],
            name="fk_cd_configuration_pipeline",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["deployment_target_id"],
            [f"{INTEGRATIONS}.deployment_targets.id"],
            name="fk_cd_configuration_target",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "pipeline_id", "version", name="uq_cd_configuration_pipeline_version"
        ),
        schema=INTEGRATIONS,
    )
    op.create_index(
        "ix_cd_configuration_organization_pipeline",
        "cd_configuration_versions",
        ["organization_id", "pipeline_id"],
        schema=INTEGRATIONS,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_cd_configuration_organization_pipeline",
        table_name="cd_configuration_versions",
        schema=INTEGRATIONS,
    )
    op.drop_table("cd_configuration_versions", schema=INTEGRATIONS)
    op.drop_index(
        "ix_deployment_targets_organization_pipeline",
        table_name="deployment_targets",
        schema=INTEGRATIONS,
    )
    op.drop_table("deployment_targets", schema=INTEGRATIONS)
