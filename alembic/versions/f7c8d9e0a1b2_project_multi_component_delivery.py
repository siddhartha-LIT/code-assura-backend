"""project multi-component delivery

Revision ID: f7c8d9e0a1b2
Revises: e3b7c9d1a420
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f7c8d9e0a1b2"
down_revision: str | Sequence[str] | None = "e3b7c9d1a420"
branch_labels = None
depends_on = None
SCHEMA = "integrations"


def upgrade() -> None:
    op.create_table(
        "component_registry_bindings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("component_id", sa.String(36), nullable=False),
        sa.Column("pipeline_id", sa.String(36), nullable=False),
        sa.Column("azure_connection_id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.String(64), nullable=False),
        sa.Column("resource_group", sa.String(255), nullable=False),
        sa.Column("registry_resource_id", sa.String(1024), nullable=False),
        sa.Column("login_server", sa.String(255), nullable=False),
        sa.Column("image_repository", sa.String(255), nullable=False),
        sa.Column("publish_mode", sa.String(32), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid()),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "component_id", name="uq_component_registry_binding"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_component_registry_project",
        "component_registry_bindings",
        ["organization_id", "project_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "project_release_bundles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("items", sa.JSON(), nullable=False),
        sa.Column("eligibility", sa.String(32), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "version", name="uq_project_release_bundle_version"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_project_release_bundles_organization_id",
        "project_release_bundles",
        ["organization_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_project_release_bundles_project_id",
        "project_release_bundles",
        ["project_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "project_cd_configuration_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("environments", sa.JSON(), nullable=False),
        sa.Column("component_ids", sa.JSON(), nullable=False),
        sa.Column("bindings", sa.JSON(), nullable=False),
        sa.Column("dependencies", sa.JSON(), nullable=False),
        sa.Column("approval_policy", sa.JSON(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "version", name="uq_project_cd_configuration_version"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_project_cd_configuration_versions_organization_id",
        "project_cd_configuration_versions",
        ["organization_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_project_cd_configuration_versions_project_id",
        "project_cd_configuration_versions",
        ["project_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "project_deployments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("bundle_id", sa.Uuid(), nullable=False),
        sa.Column("configuration_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("component_ids", sa.JSON(), nullable=False),
        sa.Column("component_records", sa.JSON(), nullable=False),
        sa.Column("migration_records", sa.JSON(), nullable=False),
        sa.Column("blockers", sa.JSON(), nullable=False),
        sa.Column("idempotency_key_hash", sa.String(64), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            "idempotency_key_hash",
            name="uq_project_deployment_idempotency",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_project_deployment_project",
        "project_deployments",
        ["organization_id", "project_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_table(
        "deployment_approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("deployment_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False),
        sa.Column("gate", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("digest_map", sa.JSON(), nullable=False),
        sa.Column("decided_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        schema=SCHEMA,
    )
    for column in ("organization_id", "project_id", "deployment_id"):
        op.create_index(
            f"ix_deployment_approvals_{column}",
            "deployment_approvals",
            [column],
            schema=SCHEMA,
        )
    op.create_table(
        "qa_evidence",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("deployment_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("external_run_id", sa.String(255), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("digest_map", sa.JSON(), nullable=False),
        sa.Column("signature_digest", sa.String(64), nullable=False),
        sa.Column("received_by_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "provider", "external_run_id", name="uq_qa_evidence_run"
        ),
        schema=SCHEMA,
    )
    for column in ("organization_id", "project_id", "deployment_id"):
        op.create_index(
            f"ix_qa_evidence_{column}", "qa_evidence", [column], schema=SCHEMA
        )


def downgrade() -> None:
    for column in ("deployment_id", "project_id", "organization_id"):
        op.drop_index(
            f"ix_qa_evidence_{column}", table_name="qa_evidence", schema=SCHEMA
        )
    op.drop_table("qa_evidence", schema=SCHEMA)
    for column in ("deployment_id", "project_id", "organization_id"):
        op.drop_index(
            f"ix_deployment_approvals_{column}",
            table_name="deployment_approvals",
            schema=SCHEMA,
        )
    op.drop_table("deployment_approvals", schema=SCHEMA)
    op.drop_index(
        "ix_project_deployment_project", table_name="project_deployments", schema=SCHEMA
    )
    op.drop_table("project_deployments", schema=SCHEMA)
    op.drop_index(
        "ix_project_cd_configuration_versions_project_id",
        table_name="project_cd_configuration_versions",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_project_cd_configuration_versions_organization_id",
        table_name="project_cd_configuration_versions",
        schema=SCHEMA,
    )
    op.drop_table("project_cd_configuration_versions", schema=SCHEMA)
    op.drop_index(
        "ix_project_release_bundles_project_id",
        table_name="project_release_bundles",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_project_release_bundles_organization_id",
        table_name="project_release_bundles",
        schema=SCHEMA,
    )
    op.drop_table("project_release_bundles", schema=SCHEMA)
    op.drop_index(
        "ix_component_registry_project",
        table_name="component_registry_bindings",
        schema=SCHEMA,
    )
    op.drop_table("component_registry_bindings", schema=SCHEMA)
