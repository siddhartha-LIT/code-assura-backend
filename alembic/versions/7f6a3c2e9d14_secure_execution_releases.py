"""durable execution queue and immutable releases

Revision ID: 7f6a3c2e9d14
Revises: 4e72c1a9d5f0
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "7f6a3c2e9d14"
down_revision: str | Sequence[str] | None = "4e72c1a9d5f0"
branch_labels = None
depends_on = None
OLTP = "oltp"
IDENTITY = "identity"
SCM = "scm"
INTEGRATIONS = "integrations"


def upgrade() -> None:
    # Supporting keys make the existing ownership hierarchy addressable by
    # composite foreign keys. IDs and business rows are not rewritten.
    op.add_column(
        "repositories",
        sa.Column(
            "pipeline_id_text",
            sa.String(36),
            sa.Computed("CAST(pipeline_id AS VARCHAR(36))", persisted=True),
            nullable=False,
        ),
        schema=SCM,
    )
    op.create_unique_constraint(
        "uq_repositories_pipeline_text_id",
        "repositories",
        ["pipeline_id_text", "id"],
        schema=SCM,
    )
    op.create_unique_constraint(
        "uq_projects_organization_id_id",
        "projects",
        ["organization_id", "id"],
        schema=OLTP,
    )
    op.create_unique_constraint(
        "uq_pipelines_project_id_id",
        "pipelines",
        ["project_id", "id"],
        schema=OLTP,
    )
    op.create_unique_constraint(
        "uq_pipeline_configs_pipeline_id_id",
        "pipeline_config_versions",
        ["pipeline_id", "id"],
        schema=OLTP,
    )
    op.create_unique_constraint(
        "uq_pipeline_runs_pipeline_id_id",
        "pipeline_runs",
        ["pipeline_id", "id"],
        schema=OLTP,
    )
    op.create_unique_constraint(
        "uq_pipeline_runs_release_evidence",
        "pipeline_runs",
        [
            "pipeline_id",
            "id",
            "config_version_id",
            "repository_id",
            "source_commit",
            "status",
        ],
        schema=OLTP,
    )
    op.create_unique_constraint(
        "uq_azure_connections_organization_id",
        "azure_connections",
        ["organization_id", "id"],
        schema=INTEGRATIONS,
    )
    op.create_unique_constraint(
        "uq_deployment_targets_tenant_chain_id",
        "deployment_targets",
        [
            "organization_id",
            "project_id",
            "pipeline_id",
            "id",
            "azure_connection_id",
            "acr_resource_id",
        ],
        schema=INTEGRATIONS,
    )
    op.create_unique_constraint(
        "uq_deployment_targets_tenant_pipeline_id",
        "deployment_targets",
        ["organization_id", "pipeline_id", "id"],
        schema=INTEGRATIONS,
    )

    op.create_foreign_key(
        "fk_pipeline_runs_pipeline_config",
        "pipeline_runs",
        "pipeline_config_versions",
        ["pipeline_id", "config_version_id"],
        ["pipeline_id", "id"],
        source_schema=OLTP,
        referent_schema=OLTP,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_pipeline_runs_pipeline_repository",
        "pipeline_runs",
        "repositories",
        ["pipeline_id", "repository_id"],
        ["pipeline_id_text", "id"],
        source_schema=OLTP,
        referent_schema=SCM,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_deployment_targets_tenant_project",
        "deployment_targets",
        "projects",
        ["organization_id", "project_id"],
        ["organization_id", "id"],
        source_schema=INTEGRATIONS,
        referent_schema=OLTP,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_deployment_targets_project_pipeline",
        "deployment_targets",
        "pipelines",
        ["project_id", "pipeline_id"],
        ["project_id", "id"],
        source_schema=INTEGRATIONS,
        referent_schema=OLTP,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_deployment_targets_tenant_azure",
        "deployment_targets",
        "azure_connections",
        ["organization_id", "azure_connection_id"],
        ["organization_id", "id"],
        source_schema=INTEGRATIONS,
        referent_schema=INTEGRATIONS,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_azure_connections_creator_membership",
        "azure_connections",
        "organization_memberships",
        ["organization_id", "created_by_user_id"],
        ["organization_id", "user_id"],
        source_schema=INTEGRATIONS,
        referent_schema=IDENTITY,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_deployment_targets_creator_membership",
        "deployment_targets",
        "organization_memberships",
        ["organization_id", "created_by_user_id"],
        ["organization_id", "user_id"],
        source_schema=INTEGRATIONS,
        referent_schema=IDENTITY,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_cd_configuration_creator_membership",
        "cd_configuration_versions",
        "organization_memberships",
        ["organization_id", "created_by_user_id"],
        ["organization_id", "user_id"],
        source_schema=INTEGRATIONS,
        referent_schema=IDENTITY,
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_cd_configuration_tenant_pipeline_target",
        "cd_configuration_versions",
        "deployment_targets",
        ["organization_id", "pipeline_id", "deployment_target_id"],
        ["organization_id", "pipeline_id", "id"],
        source_schema=INTEGRATIONS,
        referent_schema=INTEGRATIONS,
        ondelete="RESTRICT",
    )

    op.create_table(
        "execution_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("pipeline_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(255), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "cancellation_requested_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued','leased','retry_wait','cancel_requested',"
            "'cancelled','succeeded','failed')",
            name="ck_execution_jobs_status",
        ),
        sa.CheckConstraint(
            "attempt >= 0 AND max_attempts > 0 AND attempt <= max_attempts",
            name="ck_execution_jobs_attempts",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], [f"{IDENTITY}.organizations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            [f"{OLTP}.projects.organization_id", f"{OLTP}.projects.id"],
            name="fk_execution_jobs_tenant_project",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "pipeline_id"],
            [f"{OLTP}.pipelines.project_id", f"{OLTP}.pipelines.id"],
            name="fk_execution_jobs_project_pipeline",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_id", "run_id"],
            [f"{OLTP}.pipeline_runs.pipeline_id", f"{OLTP}.pipeline_runs.id"],
            name="fk_execution_jobs_pipeline_run",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_execution_jobs_run_id"),
        sa.UniqueConstraint(
            "organization_id",
            "id",
            "run_id",
            name="uq_execution_jobs_tenant_job_run",
        ),
        schema=OLTP,
    )
    op.create_index(
        "ix_execution_jobs_claim",
        "execution_jobs",
        ["status", "available_at", "created_at"],
        schema=OLTP,
    )
    op.create_index(
        "ix_execution_jobs_organization_status",
        "execution_jobs",
        ["organization_id", "status"],
        schema=OLTP,
    )

    op.create_table(
        "execution_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("sanitized_payload", sa.JSON(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "job_id", "run_id"],
            [
                f"{OLTP}.execution_jobs.organization_id",
                f"{OLTP}.execution_jobs.id",
                f"{OLTP}.execution_jobs.run_id",
            ],
            name="fk_execution_events_tenant_job_run",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema=OLTP,
    )
    op.create_index(
        "ix_execution_events_job_time",
        "execution_events",
        ["job_id", "occurred_at"],
        schema=OLTP,
    )
    op.create_index(
        "ix_execution_events_organization_time",
        "execution_events",
        ["organization_id", "occurred_at"],
        schema=OLTP,
    )

    op.create_table(
        "releases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("pipeline_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("pipeline_config_version_id", sa.String(36), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("source_commit", sa.String(255), nullable=False),
        sa.Column(
            "source_run_status",
            sa.String(50),
            server_default="passed",
            nullable=False,
        ),
        sa.Column("deployment_target_id", sa.Uuid(), nullable=False),
        sa.Column("azure_connection_id", sa.Uuid(), nullable=False),
        sa.Column("registry_resource_id", sa.String(1024), nullable=False),
        sa.Column("image_reference", sa.String(2048), nullable=False),
        sa.Column("image_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('ready','revoked')", name="ck_releases_status"),
        sa.CheckConstraint(
            "source_run_status = 'passed'", name="ck_releases_source_run_passed"
        ),
        sa.CheckConstraint(
            "image_digest ~ '^[0-9a-f]{64}$'", name="ck_releases_digest_sha256"
        ),
        sa.CheckConstraint(
            "image_reference LIKE '%@sha256:' || image_digest",
            name="ck_releases_image_reference_digest",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], [f"{IDENTITY}.organizations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], [f"{OLTP}.projects.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_id"], [f"{OLTP}.pipelines.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], [f"{OLTP}.pipeline_runs.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_config_version_id"],
            [f"{OLTP}.pipeline_config_versions.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["repository_id"], [f"{SCM}.repositories.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["deployment_target_id"],
            [f"{INTEGRATIONS}.deployment_targets.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["azure_connection_id"],
            [f"{INTEGRATIONS}.azure_connections.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], [f"{IDENTITY}.users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            [f"{OLTP}.projects.organization_id", f"{OLTP}.projects.id"],
            name="fk_releases_tenant_project",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "pipeline_id"],
            [f"{OLTP}.pipelines.project_id", f"{OLTP}.pipelines.id"],
            name="fk_releases_project_pipeline",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            [
                "pipeline_id",
                "run_id",
                "pipeline_config_version_id",
                "repository_id",
                "source_commit",
                "source_run_status",
            ],
            [
                f"{OLTP}.pipeline_runs.pipeline_id",
                f"{OLTP}.pipeline_runs.id",
                f"{OLTP}.pipeline_runs.config_version_id",
                f"{OLTP}.pipeline_runs.repository_id",
                f"{OLTP}.pipeline_runs.source_commit",
                f"{OLTP}.pipeline_runs.status",
            ],
            name="fk_releases_verified_run_evidence",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_id", "repository_id"],
            [f"{SCM}.repositories.pipeline_id_text", f"{SCM}.repositories.id"],
            name="fk_releases_pipeline_repository",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            [
                "organization_id",
                "project_id",
                "pipeline_id",
                "deployment_target_id",
                "azure_connection_id",
                "registry_resource_id",
            ],
            [
                f"{INTEGRATIONS}.deployment_targets.organization_id",
                f"{INTEGRATIONS}.deployment_targets.project_id",
                f"{INTEGRATIONS}.deployment_targets.pipeline_id",
                f"{INTEGRATIONS}.deployment_targets.id",
                f"{INTEGRATIONS}.deployment_targets.azure_connection_id",
                f"{INTEGRATIONS}.deployment_targets.acr_resource_id",
            ],
            name="fk_releases_tenant_deployment_target",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "azure_connection_id"],
            [
                f"{INTEGRATIONS}.azure_connections.organization_id",
                f"{INTEGRATIONS}.azure_connections.id",
            ],
            name="fk_releases_tenant_azure_connection",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "created_by_user_id"],
            [
                f"{IDENTITY}.organization_memberships.organization_id",
                f"{IDENTITY}.organization_memberships.user_id",
            ],
            name="fk_releases_creator_membership",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            "run_id",
            "deployment_target_id",
            name="uq_releases_run_target",
        ),
        sa.UniqueConstraint(
            "organization_id", "idempotency_key_hash", name="uq_releases_idempotency"
        ),
        sa.UniqueConstraint(
            "id",
            "image_reference",
            "image_digest",
            name="uq_releases_image_artifact_identity",
        ),
        schema=OLTP,
    )
    op.create_index(
        "ix_releases_organization_pipeline_created",
        "releases",
        ["organization_id", "pipeline_id", "created_at"],
        schema=OLTP,
    )

    op.create_table(
        "release_artifacts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("reference", sa.String(2048), nullable=False),
        sa.Column("digest_algorithm", sa.String(32), nullable=True),
        sa.Column("digest", sa.String(64), nullable=True),
        sa.Column("sanitized_metadata", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('image','build_result','test_result','security_result')",
            name="ck_release_artifacts_kind",
        ),
        sa.CheckConstraint(
            "kind <> 'image' OR (digest_algorithm = 'sha256' AND digest IS NOT NULL)",
            name="ck_release_artifacts_image_digest",
        ),
        sa.ForeignKeyConstraint(
            ["release_id", "reference", "digest"],
            [
                f"{OLTP}.releases.id",
                f"{OLTP}.releases.image_reference",
                f"{OLTP}.releases.image_digest",
            ],
            name="fk_release_artifacts_verified_image",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["release_id"], [f"{OLTP}.releases.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "release_id", "kind", "reference", name="uq_release_artifacts_identity"
        ),
        schema=OLTP,
    )
    op.create_index(
        "ix_release_artifacts_release_kind",
        "release_artifacts",
        ["release_id", "kind"],
        schema=OLTP,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_release_artifacts_release_kind", table_name="release_artifacts", schema=OLTP
    )
    op.drop_table("release_artifacts", schema=OLTP)
    op.drop_index(
        "ix_releases_organization_pipeline_created", table_name="releases", schema=OLTP
    )
    op.drop_table("releases", schema=OLTP)
    op.drop_index(
        "ix_execution_events_organization_time",
        table_name="execution_events",
        schema=OLTP,
    )
    op.drop_index(
        "ix_execution_events_job_time", table_name="execution_events", schema=OLTP
    )
    op.drop_table("execution_events", schema=OLTP)
    op.drop_index(
        "ix_execution_jobs_organization_status",
        table_name="execution_jobs",
        schema=OLTP,
    )
    op.drop_index("ix_execution_jobs_claim", table_name="execution_jobs", schema=OLTP)
    op.drop_table("execution_jobs", schema=OLTP)

    op.drop_constraint(
        "fk_cd_configuration_tenant_pipeline_target",
        "cd_configuration_versions",
        schema=INTEGRATIONS,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_cd_configuration_creator_membership",
        "cd_configuration_versions",
        schema=INTEGRATIONS,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_deployment_targets_creator_membership",
        "deployment_targets",
        schema=INTEGRATIONS,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_azure_connections_creator_membership",
        "azure_connections",
        schema=INTEGRATIONS,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_deployment_targets_tenant_azure",
        "deployment_targets",
        schema=INTEGRATIONS,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_deployment_targets_project_pipeline",
        "deployment_targets",
        schema=INTEGRATIONS,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_deployment_targets_tenant_project",
        "deployment_targets",
        schema=INTEGRATIONS,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_pipeline_runs_pipeline_repository",
        "pipeline_runs",
        schema=OLTP,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_pipeline_runs_pipeline_config",
        "pipeline_runs",
        schema=OLTP,
        type_="foreignkey",
    )

    op.drop_constraint(
        "uq_deployment_targets_tenant_pipeline_id",
        "deployment_targets",
        schema=INTEGRATIONS,
        type_="unique",
    )
    op.drop_constraint(
        "uq_deployment_targets_tenant_chain_id",
        "deployment_targets",
        schema=INTEGRATIONS,
        type_="unique",
    )
    op.drop_constraint(
        "uq_azure_connections_organization_id",
        "azure_connections",
        schema=INTEGRATIONS,
        type_="unique",
    )
    op.drop_constraint(
        "uq_pipeline_runs_release_evidence",
        "pipeline_runs",
        schema=OLTP,
        type_="unique",
    )
    op.drop_constraint(
        "uq_pipeline_runs_pipeline_id_id",
        "pipeline_runs",
        schema=OLTP,
        type_="unique",
    )
    op.drop_constraint(
        "uq_pipeline_configs_pipeline_id_id",
        "pipeline_config_versions",
        schema=OLTP,
        type_="unique",
    )
    op.drop_constraint(
        "uq_pipelines_project_id_id",
        "pipelines",
        schema=OLTP,
        type_="unique",
    )
    op.drop_constraint(
        "uq_projects_organization_id_id",
        "projects",
        schema=OLTP,
        type_="unique",
    )
    op.drop_constraint(
        "uq_repositories_pipeline_text_id",
        "repositories",
        schema=SCM,
        type_="unique",
    )
    op.drop_column("repositories", "pipeline_id_text", schema=SCM)
