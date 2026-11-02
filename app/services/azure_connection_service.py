"""Tenant-safe Azure connection lifecycle and reusable resource discovery."""

from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from app.core.exceptions import EntityNotFoundError, OperationNotReadyError
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnection,
    AzureConnectionStatus,
    AzureResource,
    AzureValidationResult,
)
from app.services.integrations.azure_provider import (
    AzureDiscoveryPort,
    AzureProviderError,
)


class AzureConnectionStorePort(Protocol):
    def add(self, connection: AzureConnection) -> None: ...
    def replace(self, connection: AzureConnection) -> None: ...
    def get_for_organization(
        self, connection_id: UUID, organization_id: UUID
    ) -> AzureConnection | None: ...
    def list_for_organization(
        self, organization_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[AzureConnection, ...], int]: ...
    def delete_for_organization(
        self, connection_id: UUID, organization_id: UUID
    ) -> bool: ...


class AzureConnectionService:
    def __init__(
        self,
        store: AzureConnectionStorePort,
        provider: AzureDiscoveryPort,
    ) -> None:
        self._store = store
        self._provider = provider

    def create(
        self,
        *,
        organization_id: UUID,
        created_by_user_id: UUID | None,
        name: str,
        tenant_id: str,
        authentication_method: AzureAuthenticationMethod,
        client_id: str | None,
        default_subscription_id: str | None,
    ) -> AzureConnection:
        connection = AzureConnection(
            organization_id=organization_id,
            created_by_user_id=created_by_user_id,
            name=name,
            tenant_id=tenant_id,
            authentication_method=authentication_method,
            client_id=client_id,
            default_subscription_id=default_subscription_id,
        )
        self._store.add(connection)
        return connection

    def get(self, organization_id: UUID, connection_id: UUID) -> AzureConnection:
        connection = self._store.get_for_organization(connection_id, organization_id)
        if connection is None:
            raise EntityNotFoundError("Azure connection", connection_id)
        return connection

    def list(
        self, organization_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[AzureConnection, ...], int]:
        return self._store.list_for_organization(organization_id, offset, limit)

    def update(
        self,
        *,
        organization_id: UUID,
        connection_id: UUID,
        name: str,
        tenant_id: str,
        authentication_method: AzureAuthenticationMethod,
        client_id: str | None,
        default_subscription_id: str | None,
    ) -> AzureConnection:
        current = self.get(organization_id, connection_id)
        updated = AzureConnection(
            id=current.id,
            organization_id=current.organization_id,
            created_by_user_id=current.created_by_user_id,
            name=name,
            tenant_id=tenant_id,
            authentication_method=authentication_method,
            client_id=client_id,
            default_subscription_id=default_subscription_id,
            status=AzureConnectionStatus.UNVALIDATED,
            created_at=current.created_at,
            updated_at=datetime.now(UTC),
        )
        self._store.replace(updated)
        return updated

    def delete(self, organization_id: UUID, connection_id: UUID) -> None:
        if not self._store.delete_for_organization(connection_id, organization_id):
            raise EntityNotFoundError("Azure connection", connection_id)

    def validate(
        self, organization_id: UUID, connection_id: UUID
    ) -> AzureValidationResult:
        connection = self.get(organization_id, connection_id)
        validated_at = datetime.now(UTC)
        try:
            subscriptions = self._provider.subscriptions(connection)
            if (
                connection.default_subscription_id
                and connection.default_subscription_id
                not in {item.subscription_id for item in subscriptions}
            ):
                raise AzureProviderError(
                    "SUBSCRIPTION_NOT_ACCESSIBLE",
                    "The configured subscription is not accessible to this identity",
                    access_denied=True,
                )
        except AzureProviderError as exc:
            failed = connection.mark_error(
                code=exc.code,
                message=exc.safe_message,
                validated_at=validated_at,
            )
            self._store.replace(failed)
            return AzureValidationResult(connection=failed, valid=False)
        connected = connection.mark_connected(validated_at=validated_at)
        self._store.replace(connected)
        return AzureValidationResult(
            connection=connected,
            valid=True,
            subscriptions=subscriptions,
        )

    def subscriptions(
        self, organization_id: UUID, connection_id: UUID
    ) -> tuple[AzureResource, ...]:
        connection = self._connected(organization_id, connection_id)
        return self._provider.subscriptions(connection)

    def resource_groups(
        self, organization_id: UUID, connection_id: UUID, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        connection = self._connected(organization_id, connection_id)
        self._require_subscription(connection, subscription_id)
        return self._provider.resource_groups(connection, subscription_id)

    def registries(
        self, organization_id: UUID, connection_id: UUID, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        connection = self._connected(organization_id, connection_id)
        self._require_subscription(connection, subscription_id)
        return self._provider.registries(connection, subscription_id)

    def container_apps(
        self, organization_id: UUID, connection_id: UUID, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        connection = self._connected(organization_id, connection_id)
        self._require_subscription(connection, subscription_id)
        return self._provider.container_apps(connection, subscription_id)

    def container_app_environments(
        self, organization_id: UUID, connection_id: UUID, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        connection = self._connected(organization_id, connection_id)
        self._require_subscription(connection, subscription_id)
        return self._provider.container_app_environments(connection, subscription_id)

    def container_app_jobs(
        self, organization_id: UUID, connection_id: UUID, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        connection = self._connected(organization_id, connection_id)
        self._require_subscription(connection, subscription_id)
        return self._provider.container_app_jobs(connection, subscription_id)

    def managed_identities(
        self, organization_id: UUID, connection_id: UUID, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        connection = self._connected(organization_id, connection_id)
        self._require_subscription(connection, subscription_id)
        return self._provider.managed_identities(connection, subscription_id)

    def authorize_resource_operation(
        self,
        organization_id: UUID,
        connection_id: UUID,
        subscription_id: str,
    ) -> AzureConnection:
        """Return a connected tenant-owned connection for an ARM operation."""
        connection = self._connected(organization_id, connection_id)
        self._require_subscription(connection, subscription_id)
        return connection

    def _connected(self, organization_id: UUID, connection_id: UUID) -> AzureConnection:
        connection = self.get(organization_id, connection_id)
        if connection.status is not AzureConnectionStatus.CONNECTED:
            raise OperationNotReadyError(
                "Azure connection must pass validation before resource discovery"
            )
        return connection

    def _require_subscription(
        self, connection: AzureConnection, subscription_id: str
    ) -> None:
        normalized = subscription_id.strip()
        if not normalized:
            raise OperationNotReadyError("Azure subscription ID is required")
        accessible = {
            item.subscription_id for item in self._provider.subscriptions(connection)
        }
        if normalized not in accessible:
            raise AzureProviderError(
                "SUBSCRIPTION_NOT_ACCESSIBLE",
                "The requested subscription is not accessible to this identity",
                access_denied=True,
            )
