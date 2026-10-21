from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.azure import AzureConnectionModel
from app.models.deployment import DeploymentTargetModel
from app.models.identity import OrganizationModel, UserModel
from app.models.repository import RepositoryModel


class ReleaseModel(Base):
    __tablename__ = "releases"
    __table_args__ = (
        CheckConstraint("status IN ('ready','revoked')", name="ck_releases_status"),
        CheckConstraint(
            "source_run_status = 'passed'", name="ck_releases_source_run_passed"
        ),
        CheckConstraint(
            "image_digest ~ '^[0-9a-f]{64}$'", name="ck_releases_digest_sha256"
        ),
        CheckConstraint(
            "image_reference LIKE '%@sha256:' || image_digest",
            name="ck_releases_image_reference_digest",
        ),
        UniqueConstraint(
            "organization_id",
            "run_id",
            "deployment_target_id",
            name="uq_releases_run_target",
        ),
        UniqueConstraint(
            "organization_id", "idempotency_key_hash", name="uq_releases_idempotency"
        ),
        UniqueConstraint(
            "id",
            "image_reference",
            "image_digest",
            name="uq_releases_image_artifact_identity",
        ),
        Index(
            "ix_releases_organization_pipeline_created",
            "organization_id",
            "pipeline_id",
            "created_at",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_releases_tenant_project",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "pipeline_id"],
            ["pipelines.project_id", "pipelines.id"],
            name="fk_releases_project_pipeline",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "pipeline_id",
                "run_id",
                "pipeline_config_version_id",
                "repository_id",
                "source_commit",
                "source_run_status",
            ],
            [
                "pipeline_runs.pipeline_id",
                "pipeline_runs.id",
                "pipeline_runs.config_version_id",
                "pipeline_runs.repository_id",
                "pipeline_runs.source_commit",
                "pipeline_runs.status",
            ],
            name="fk_releases_verified_run_evidence",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["pipeline_id", "repository_id"],
            [RepositoryModel.pipeline_id_text, RepositoryModel.id],
            name="fk_releases_pipeline_repository",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            [
                "organization_id",
                "project_id",
                "pipeline_id",
                "deployment_target_id",
                "azure_connection_id",
                "registry_resource_id",
            ],
            [
                DeploymentTargetModel.organization_id,
                DeploymentTargetModel.project_id,
                DeploymentTargetModel.pipeline_id,
                DeploymentTargetModel.id,
                DeploymentTargetModel.azure_connection_id,
                DeploymentTargetModel.acr_resource_id,
            ],
            name="fk_releases_tenant_deployment_target",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["organization_id", "azure_connection_id"],
            [AzureConnectionModel.organization_id, AzureConnectionModel.id],
            name="fk_releases_tenant_azure_connection",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["organization_id", "created_by_user_id"],
            [
                "identity.organization_memberships.organization_id",
                "identity.organization_memberships.user_id",
            ],
            name="fk_releases_creator_membership",
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    pipeline_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipelines.id", ondelete="RESTRICT"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipeline_runs.id", ondelete="RESTRICT"), nullable=False
    )
    pipeline_config_version_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("pipeline_config_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(RepositoryModel.id, ondelete="RESTRICT", use_alter=True),
        nullable=False,
    )
    source_commit: Mapped[str] = mapped_column(String(255), nullable=False)
    source_run_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="passed", server_default="passed"
    )
    deployment_target_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(DeploymentTargetModel.id, ondelete="RESTRICT", use_alter=True),
        nullable=False,
    )
    azure_connection_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(AzureConnectionModel.id, ondelete="RESTRICT", use_alter=True),
        nullable=False,
    )
    registry_resource_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    image_reference: Mapped[str] = mapped_column(String(2048), nullable=False)
    image_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(UserModel.id, ondelete="RESTRICT"), nullable=False
    )
    idempotency_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ReleaseArtifactModel(Base):
    __tablename__ = "release_artifacts"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('image','build_result','test_result','security_result')",
            name="ck_release_artifacts_kind",
        ),
        CheckConstraint(
            "kind <> 'image' OR (digest_algorithm = 'sha256' AND digest IS NOT NULL)",
            name="ck_release_artifacts_image_digest",
        ),
        ForeignKeyConstraint(
            ["release_id", "reference", "digest"],
            ["releases.id", "releases.image_reference", "releases.image_digest"],
            name="fk_release_artifacts_verified_image",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "release_id", "kind", "reference", name="uq_release_artifacts_identity"
        ),
        Index("ix_release_artifacts_release_kind", "release_id", "kind"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    release_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("releases.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    reference: Mapped[str] = mapped_column(String(2048), nullable=False)
    digest_algorithm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sanitized_metadata: Mapped[dict[str, object]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
