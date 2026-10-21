"""Persistent deployment targets and immutable CD configuration versions."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import IntegrationsBase


class DeploymentTargetModel(IntegrationsBase):
    # Cross-schema ownership and creator-membership FKs are Alembic-owned because
    # identity/OLTP tables intentionally use separate MetaData registries.
    __tablename__ = "deployment_targets"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "pipeline_id",
            "environment",
            name="uq_deployment_targets_pipeline_environment",
        ),
        UniqueConstraint(
            "organization_id",
            "project_id",
            "pipeline_id",
            "id",
            "azure_connection_id",
            "acr_resource_id",
            name="uq_deployment_targets_tenant_chain_id",
        ),
        UniqueConstraint(
            "organization_id",
            "pipeline_id",
            "id",
            name="uq_deployment_targets_tenant_pipeline_id",
        ),
        CheckConstraint(
            "environment IN ('dev')", name="ck_deployment_targets_environment"
        ),
        Index(
            "ix_deployment_targets_organization_pipeline",
            "organization_id",
            "pipeline_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    pipeline_id: Mapped[str] = mapped_column(String(36), nullable=False)
    azure_connection_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    subscription_id: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_group: Mapped[str] = mapped_column(String(255), nullable=False)
    acr_resource_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    container_app_environment_resource_id: Mapped[str] = mapped_column(
        String(1024), nullable=False
    )
    container_app_resource_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    environment: Mapped[str] = mapped_column(String(16), nullable=False)
    created_by_user_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    validated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class CDConfigurationModel(IntegrationsBase):
    # Cross-schema ownership and creator-membership FKs are Alembic-owned.
    __tablename__ = "cd_configuration_versions"
    __table_args__ = (
        UniqueConstraint(
            "pipeline_id", "version", name="uq_cd_configuration_pipeline_version"
        ),
        CheckConstraint(
            "environment IN ('dev')", name="ck_cd_configuration_environment"
        ),
        CheckConstraint(
            "version > 0 AND strategy_version > 0",
            name="ck_cd_configuration_positive_versions",
        ),
        CheckConstraint(
            "strategy_key IN ('single_revision', 'blue_green', 'canary')",
            name="ck_cd_configuration_strategy",
        ),
        Index(
            "ix_cd_configuration_organization_pipeline",
            "organization_id",
            "pipeline_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    pipeline_id: Mapped[str] = mapped_column(String(36), nullable=False)
    deployment_target_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(16), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    strategy_key: Mapped[str] = mapped_column(String(32), nullable=False)
    strategy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    release_digest: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    migration_policy: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    health_policy: Mapped[dict] = mapped_column(JSON, nullable=False)
    approval_policy: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_by_user_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
