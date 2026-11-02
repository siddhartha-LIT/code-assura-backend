"""Persistence for project-level multi-component delivery."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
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


class ComponentRegistryBindingModel(IntegrationsBase):
    __tablename__ = "component_registry_bindings"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "component_id", name="uq_component_registry_binding"
        ),
        Index("ix_component_registry_project", "organization_id", "project_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    component_id: Mapped[str] = mapped_column(String(36), nullable=False)
    pipeline_id: Mapped[str] = mapped_column(String(36), nullable=False)
    azure_connection_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    subscription_id: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_group: Mapped[str] = mapped_column(String(255), nullable=False)
    registry_resource_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    login_server: Mapped[str] = mapped_column(String(255), nullable=False)
    image_repository: Mapped[str] = mapped_column(String(255), nullable=False)
    publish_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by_user_id: Mapped[UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ProjectReleaseBundleModel(IntegrationsBase):
    __tablename__ = "project_release_bundles"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "version", name="uq_project_release_bundle_version"
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    items: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    eligibility: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProjectCDConfigurationModel(IntegrationsBase):
    __tablename__ = "project_cd_configuration_versions"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "version", name="uq_project_cd_configuration_version"
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    environments: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    component_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    bindings: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    dependencies: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    approval_policy: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProjectDeploymentModel(IntegrationsBase):
    __tablename__ = "project_deployments"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "idempotency_key_hash",
            name="uq_project_deployment_idempotency",
        ),
        Index(
            "ix_project_deployment_project",
            "organization_id",
            "project_id",
            "created_at",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    bundle_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    configuration_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    component_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    component_records: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    migration_records: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    blockers: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    idempotency_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class DeploymentApprovalModel(IntegrationsBase):
    __tablename__ = "deployment_approvals"
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    deployment_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    environment: Mapped[str] = mapped_column(String(16), nullable=False)
    gate: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    digest_map: Mapped[dict] = mapped_column(JSON, nullable=False)
    decided_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class QAEvidenceModel(IntegrationsBase):
    __tablename__ = "qa_evidence"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "provider", "external_run_id", name="uq_qa_evidence_run"
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    deployment_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    external_run_id: Mapped[str] = mapped_column(String(255), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    digest_map: Mapped[dict] = mapped_column(JSON, nullable=False)
    signature_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    received_by_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
