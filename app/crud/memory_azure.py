"""In-memory Azure connection store for isolated tests and local development."""

from threading import RLock
from uuid import UUID

from app.core.exceptions import ConflictError
from app.domain.integrations.azure import AzureConnection, AzureRunnerBinding


class InMemoryAzureConnectionStore:
    def __init__(self) -> None:
        self._items: dict[UUID, AzureConnection] = {}
        self._lock = RLock()

    def add(self, connection: AzureConnection) -> None:
        with self._lock:
            if any(
                item.organization_id == connection.organization_id
                and item.name.casefold() == connection.name.casefold()
                for item in self._items.values()
            ):
                raise ConflictError(
                    "An Azure connection with this name already exists"
                )
            self._items[connection.id] = connection

    def replace(self, connection: AzureConnection) -> None:
        with self._lock:
            if connection.id not in self._items:
                raise KeyError(connection.id)
            if any(
                item.id != connection.id
                and item.organization_id == connection.organization_id
                and item.name.casefold() == connection.name.casefold()
                for item in self._items.values()
            ):
                raise ConflictError(
                    "An Azure connection with this name already exists"
                )
            self._items[connection.id] = connection

    def get_for_organization(
        self, connection_id: UUID, organization_id: UUID
    ) -> AzureConnection | None:
        with self._lock:
            item = self._items.get(connection_id)
            return item if item and item.organization_id == organization_id else None

    def list_for_organization(
        self, organization_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[AzureConnection, ...], int]:
        with self._lock:
            items = sorted(
                (
                    item
                    for item in self._items.values()
                    if item.organization_id == organization_id
                ),
                key=lambda item: (item.created_at, item.id),
            )
            return tuple(items[offset : offset + limit]), len(items)

    def delete_for_organization(
        self, connection_id: UUID, organization_id: UUID
    ) -> bool:
        with self._lock:
            item = self._items.get(connection_id)
            if item is None or item.organization_id != organization_id:
                return False
            del self._items[connection_id]
            return True


class InMemoryAzureRunnerBindingStore:
    def __init__(self) -> None:
        self._items: dict[UUID, AzureRunnerBinding] = {}
        self.audit_events: list[dict[str, object]] = []
        self._lock = RLock()

    def get_for_organization(self, organization_id: UUID) -> AzureRunnerBinding | None:
        with self._lock:
            return self._items.get(organization_id)

    def save(
        self, binding: AzureRunnerBinding, actor_user_id: UUID
    ) -> AzureRunnerBinding:
        with self._lock:
            action = (
                "azure.runner_binding.update"
                if binding.organization_id in self._items
                else "azure.runner_binding.create"
            )
            self._items[binding.organization_id] = binding
            self.audit_events.append(
                {
                    "organization_id": binding.organization_id,
                    "actor_user_id": actor_user_id,
                    "action": action,
                    "resource_id": binding.id,
                    "execution_enabled": False,
                }
            )
            return binding
