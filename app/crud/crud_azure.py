"""PostgreSQL persistence for organization-scoped Azure connections."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnection,
    AzureConnectionStatus,
    AzureRunnerBinding,
)
from app.models.azure import AzureConnectionModel, AzureRunnerBindingModel
from app.models.identity import AuditEventModel, OrganizationMembershipModel


def _domain(row: AzureConnectionModel) -> AzureConnection:
    return AzureConnection(
        id=row.id,
        organization_id=row.organization_id,
        name=row.name,
        tenant_id=row.tenant_id,
        client_id=row.client_id,
        authentication_method=AzureAuthenticationMethod(row.authentication_method),
        default_subscription_id=row.default_subscription_id,
        status=AzureConnectionStatus(row.status),
        last_validated_at=row.last_validated_at,
        last_error_code=row.last_error_code,
        last_error_message=row.last_error_message,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _binding_domain(row: AzureRunnerBindingModel) -> AzureRunnerBinding:
    return AzureRunnerBinding(
        id=row.id,
        organization_id=row.organization_id,
        connection_id=row.connection_id,
        subscription_id=row.subscription_id,
        resource_group_name=row.resource_group_name,
        container_apps_environment_resource_id=row.container_apps_environment_resource_id,
        container_apps_job_resource_id=row.container_apps_job_resource_id,
        acr_registry_resource_id=row.acr_registry_resource_id,
        acr_task_resource_id=row.acr_task_resource_id,
        blob_container_resource_id=row.blob_container_resource_id,
        control_plane_identity_resource_id=row.control_plane_identity_resource_id,
        workload_identity_resource_id=row.workload_identity_resource_id,
        runner_image=row.runner_image,
        cpu_millis=row.cpu_millis,
        memory_mib=row.memory_mib,
        timeout_seconds=row.timeout_seconds,
        allowed_resource_ids=tuple(row.allowed_resource_ids),
        execution_enabled=row.execution_enabled,
        created_by_user_id=row.created_by_user_id,
        updated_by_user_id=row.updated_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlAzureConnectionStore:
    def __init__(self, session: Session) -> None:
        self._session = session

    @staticmethod
    def _apply(row: AzureConnectionModel, connection: AzureConnection) -> None:
        row.name = connection.name
        row.tenant_id = connection.tenant_id
        row.client_id = connection.client_id
        row.authentication_method = connection.authentication_method.value
        row.default_subscription_id = connection.default_subscription_id
        row.status = connection.status.value
        row.last_validated_at = connection.last_validated_at
        row.last_error_code = connection.last_error_code
        row.last_error_message = connection.last_error_message
        row.updated_at = connection.updated_at

    def _commit(self) -> None:
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "An Azure connection with this name already exists"
            ) from exc

    def add(self, connection: AzureConnection) -> None:
        row = AzureConnectionModel(
            id=connection.id,
            organization_id=connection.organization_id,
            created_by_user_id=connection.created_by_user_id,
            created_at=connection.created_at,
            updated_at=connection.updated_at,
        )
        self._apply(row, connection)
        self._session.add(row)
        self._commit()

    def replace(self, connection: AzureConnection) -> None:
        row = self._session.get(AzureConnectionModel, connection.id)
        if row is None or row.organization_id != connection.organization_id:
            raise KeyError(connection.id)
        self._apply(row, connection)
        self._commit()

    def get_for_organization(
        self, connection_id: UUID, organization_id: UUID
    ) -> AzureConnection | None:
        row = self._session.scalar(
            select(AzureConnectionModel).where(
                AzureConnectionModel.id == connection_id,
                AzureConnectionModel.organization_id == organization_id,
            )
        )
        return _domain(row) if row else None

    def list_for_organization(
        self, organization_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[AzureConnection, ...], int]:
        where = AzureConnectionModel.organization_id == organization_id
        total = self._session.scalar(
            select(func.count()).select_from(AzureConnectionModel).where(where)
        )
        rows = self._session.scalars(
            select(AzureConnectionModel)
            .where(where)
            .order_by(AzureConnectionModel.created_at, AzureConnectionModel.id)
            .offset(offset)
            .limit(limit)
        ).all()
        return tuple(_domain(row) for row in rows), total or 0

    def delete_for_organization(
        self, connection_id: UUID, organization_id: UUID
    ) -> bool:
        row = self._session.scalar(
            select(AzureConnectionModel).where(
                AzureConnectionModel.id == connection_id,
                AzureConnectionModel.organization_id == organization_id,
            )
        )
        if row is None:
            return False
        self._session.delete(row)
        self._session.commit()
        return True


class SqlAzureRunnerBindingStore:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_for_organization(self, organization_id: UUID) -> AzureRunnerBinding | None:
        row = self._session.scalar(
            select(AzureRunnerBindingModel).where(
                AzureRunnerBindingModel.organization_id == organization_id
            )
        )
        return _binding_domain(row) if row else None

    @staticmethod
    def _apply(row: AzureRunnerBindingModel, binding: AzureRunnerBinding) -> None:
        for name in (
            "connection_id",
            "subscription_id",
            "resource_group_name",
            "container_apps_environment_resource_id",
            "container_apps_job_resource_id",
            "acr_registry_resource_id",
            "acr_task_resource_id",
            "blob_container_resource_id",
            "control_plane_identity_resource_id",
            "workload_identity_resource_id",
            "runner_image",
            "cpu_millis",
            "memory_mib",
            "timeout_seconds",
            "execution_enabled",
            "updated_by_user_id",
            "updated_at",
        ):
            setattr(row, name, getattr(binding, name))
        row.allowed_resource_ids = list(binding.allowed_resource_ids)

    def save(
        self, binding: AzureRunnerBinding, actor_user_id: UUID
    ) -> AzureRunnerBinding:
        row = self._session.scalar(
            select(AzureRunnerBindingModel).where(
                AzureRunnerBindingModel.organization_id == binding.organization_id
            )
        )
        created = row is None
        if row is None:
            row = AzureRunnerBindingModel(
                id=binding.id,
                organization_id=binding.organization_id,
                created_by_user_id=actor_user_id,
                created_at=binding.created_at,
            )
            self._session.add(row)
        self._apply(row, binding)
        membership = self._session.scalar(
            select(OrganizationMembershipModel).where(
                OrganizationMembershipModel.organization_id
                == binding.organization_id,
                OrganizationMembershipModel.user_id == actor_user_id,
                OrganizationMembershipModel.status == "active",
            )
        )
        if membership is None:
            self._session.rollback()
            raise ConflictError(
                "active organization membership is required for runner binding audit"
            )
        self._session.add(
            AuditEventModel(
                organization_id=binding.organization_id,
                actor_type="user",
                actor_membership_id=membership.id,
                actor_user_id=actor_user_id,
                actor_service_principal_id=None,
                action=(
                    "azure.runner_binding.create"
                    if created
                    else "azure.runner_binding.update"
                ),
                resource_type="azure_runner_binding",
                resource_id=str(binding.id),
                decision="allowed",
                sanitized_metadata={
                    "connection_id": str(binding.connection_id),
                    "subscription_id": binding.subscription_id,
                    "resource_group_name": binding.resource_group_name,
                    "execution_enabled": False,
                },
            )
        )
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError("Azure runner binding could not be saved") from exc
        return binding
