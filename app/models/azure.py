"""Persistent organization-scoped Azure cloud connections."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import IntegrationsBase


class AzureConnectionModel(IntegrationsBase):
    # Alembic owns the cross-schema identity foreign keys. Identity and
    # integrations intentionally use separate MetaData registries, so declaring
    # those ForeignKey objects here makes SQLAlchemy fail while sorting an INSERT
    # because the referenced identity tables are absent from this registry.
    __tablename__ = "azure_connections"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "name",
            name="uq_azure_connections_organization_name",
        ),
        UniqueConstraint(
            "organization_id", "id", name="uq_azure_connections_organization_id"
        ),
        CheckConstraint(
            "authentication_method IN "
            "('managed_identity', 'workload_identity', 'azure_cli')",
            name="ck_azure_connections_authentication_method",
        ),
        CheckConstraint(
            "status IN ('unvalidated', 'connected', 'error')",
            name="ck_azure_connections_status",
        ),
        CheckConstraint(
            "authentication_method = 'azure_cli' OR client_id IS NOT NULL",
            name="ck_azure_connections_client_id_required",
        ),
        Index(
            "ix_azure_connections_organization_status",
            "organization_id",
            "status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    authentication_method: Mapped[str] = mapped_column(String(32), nullable=False)
    default_subscription_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="unvalidated",
        server_default="unvalidated",
    )
    last_validated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(
        String(500), nullable=True
    )
    created_by_user_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        nullable=True,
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


class AzureRunnerBindingModel(IntegrationsBase):
    __tablename__ = "azure_runner_bindings"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", name="uq_azure_runner_bindings_organization"
        ),
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            [
                f"{AzureConnectionModel.__table__.fullname}.organization_id",
                f"{AzureConnectionModel.__table__.fullname}.id",
            ],
            name="fk_runner_bindings_organization_connection",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "execution_enabled = false",
            name="ck_runner_bindings_execution_disabled",
        ),
        CheckConstraint(
            "cpu_millis BETWEEN 250 AND 4000",
            name="ck_runner_bindings_cpu_limit",
        ),
        CheckConstraint(
            "memory_mib BETWEEN 256 AND 8192",
            name="ck_runner_bindings_memory_limit",
        ),
        CheckConstraint(
            "timeout_seconds BETWEEN 60 AND 3600",
            name="ck_runner_bindings_timeout_limit",
        ),
        Index(
            "ix_runner_bindings_connection",
            "organization_id",
            "connection_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    connection_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    subscription_id: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_group_name: Mapped[str] = mapped_column(String(90), nullable=False)
    container_apps_environment_resource_id: Mapped[str] = mapped_column(
        String(1024), nullable=False
    )
    container_apps_job_resource_id: Mapped[str] = mapped_column(
        String(1024), nullable=False
    )
    acr_registry_resource_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    acr_task_resource_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    blob_container_resource_id: Mapped[str] = mapped_column(
        String(1024), nullable=False
    )
    control_plane_identity_resource_id: Mapped[str] = mapped_column(
        String(1024), nullable=False
    )
    workload_identity_resource_id: Mapped[str] = mapped_column(
        String(1024), nullable=False
    )
    runner_image: Mapped[str] = mapped_column(String(1024), nullable=False)
    cpu_millis: Mapped[int] = mapped_column(Integer, nullable=False)
    memory_mib: Mapped[int] = mapped_column(Integer, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    allowed_resource_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    execution_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_by_user_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    updated_by_user_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
