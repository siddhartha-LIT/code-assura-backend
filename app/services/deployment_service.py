"""Tenant-safe deployment target validation and versioned CD configuration."""

from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from app.core.exceptions import EntityNotFoundError, OperationNotReadyError
from app.domain.deployments import (
    STRATEGIES,
    CDConfiguration,
    DeploymentEnvironment,
    DeploymentStrategyKind,
    DeploymentTarget,
    strategy_definition,
)
from app.services.azure_connection_service import AzureConnectionService


class DeploymentStorePort(Protocol):
    def save_target(self, target: DeploymentTarget) -> None: ...
    def get_target(
        self, target_id: UUID, organization_id: UUID
    ) -> DeploymentTarget | None: ...
    def list_targets(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> tuple[DeploymentTarget, ...]: ...
    def add_configuration(self, configuration: CDConfiguration) -> None: ...
    def next_configuration_version(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> int: ...
    def list_configurations(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> tuple[CDConfiguration, ...]: ...


class DeploymentConfigurationService:
    def __init__(
        self, store: DeploymentStorePort, azure: AzureConnectionService
    ) -> None:
        self._store = store
        self._azure = azure

    @staticmethod
    def strategies():
        return STRATEGIES

    @staticmethod
    def _find(resources, resource_id: str, label: str):
        match = next(
            (
                item
                for item in resources
                if item.id.casefold() == resource_id.casefold()
            ),
            None,
        )
        if match is None:
            raise OperationNotReadyError(
                f"Selected {label} is not accessible through this Azure connection"
            )
        return match

    def save_target(
        self,
        *,
        organization_id: UUID,
        project_id: UUID,
        pipeline_id: UUID,
        created_by_user_id: UUID | None,
        target_id: UUID | None = None,
        **values,
    ) -> DeploymentTarget:
        now = datetime.now(UTC)
        connection_id = values["azure_connection_id"]
        subscription_id = values["subscription_id"].strip()
        resource_group = values["resource_group"].strip()
        self._azure.get(organization_id, connection_id)
        groups = self._azure.resource_groups(
            organization_id, connection_id, subscription_id
        )
        if not any(
            item.name.casefold() == resource_group.casefold() for item in groups
        ):
            raise OperationNotReadyError(
                "Selected Azure resource group is not accessible"
            )
        registry = self._find(
            self._azure.registries(organization_id, connection_id, subscription_id),
            values["acr_resource_id"],
            "ACR registry",
        )
        environment = self._find(
            self._azure.container_app_environments(
                organization_id, connection_id, subscription_id
            ),
            values["container_app_environment_resource_id"],
            "Container Apps environment",
        )
        app = self._find(
            self._azure.container_apps(organization_id, connection_id, subscription_id),
            values["container_app_resource_id"],
            "Container App",
        )
        # The managed environment may be an authorized cross-resource-group
        # environment. The registry and workload app remain scoped to the
        # selected target resource group; app.environmentId proves membership.
        for resource, label in (
            (registry, "ACR registry"),
            (app, "Container App"),
        ):
            if (
                resource.resource_group
                and resource.resource_group.casefold() != resource_group.casefold()
            ):
                raise OperationNotReadyError(
                    f"Selected {label} does not belong to the selected resource group"
                )
        app_environment = app.properties.get(
            "managedEnvironmentId"
        ) or app.properties.get("environmentId")
        if (
            isinstance(app_environment, str)
            and app_environment
            and app_environment.casefold() != environment.id.casefold()
        ):
            raise OperationNotReadyError(
                "Selected Container App does not belong to the selected environment"
            )
        current = (
            self._store.get_target(target_id, organization_id) if target_id else None
        )
        if target_id and current is None:
            raise EntityNotFoundError("Deployment target", target_id)
        if current and current.pipeline_id != pipeline_id:
            raise EntityNotFoundError("Deployment target", target_id)
        target = DeploymentTarget(
            id=current.id if current else uuid4(),
            organization_id=organization_id,
            project_id=project_id,
            pipeline_id=pipeline_id,
            created_by_user_id=current.created_by_user_id
            if current
            else created_by_user_id,
            created_at=current.created_at if current else now,
            updated_at=now,
            validated_at=now,
            **values,
        )
        self._store.save_target(target)
        return target

    def get_target(
        self, organization_id: UUID, pipeline_id: UUID, target_id: UUID
    ) -> DeploymentTarget:
        target = self._store.get_target(target_id, organization_id)
        if target is None or target.pipeline_id != pipeline_id:
            raise EntityNotFoundError("Deployment target", target_id)
        return target

    def list_targets(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> tuple[DeploymentTarget, ...]:
        return self._store.list_targets(organization_id, pipeline_id)

    def publish_configuration(
        self,
        *,
        organization_id: UUID,
        pipeline_id: UUID,
        created_by_user_id: UUID | None,
        deployment_target_id: UUID,
        environment: DeploymentEnvironment,
        strategy_key: DeploymentStrategyKind,
        strategy_version: int,
        release_digest: str | None,
        migration_policy: dict | None,
        health_policy: dict,
        approval_policy: dict,
    ) -> CDConfiguration:
        target = self.get_target(organization_id, pipeline_id, deployment_target_id)
        if target.environment is not environment:
            raise OperationNotReadyError(
                "CD configuration environment does not match its deployment target"
            )
        strategy = strategy_definition(strategy_key, strategy_version)
        if environment not in strategy.environments:
            raise OperationNotReadyError(
                "Deployment strategy is not supported in this environment"
            )
        configuration = CDConfiguration(
            organization_id=organization_id,
            pipeline_id=pipeline_id,
            deployment_target_id=deployment_target_id,
            environment=environment,
            version=self._store.next_configuration_version(
                organization_id, pipeline_id
            ),
            strategy_key=strategy_key,
            strategy_version=strategy_version,
            release_digest=release_digest,
            migration_policy=migration_policy,
            health_policy=health_policy,
            approval_policy=approval_policy,
            created_by_user_id=created_by_user_id,
        )
        self._store.add_configuration(configuration)
        return configuration

    def list_configurations(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> tuple[CDConfiguration, ...]:
        return self._store.list_configurations(organization_id, pipeline_id)
