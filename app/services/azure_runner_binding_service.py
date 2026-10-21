"""Organization-scoped Azure runner binding and GET-only readiness checks."""

from datetime import UTC, datetime
from fnmatch import fnmatchcase
from typing import Protocol
from uuid import UUID, uuid4

from app.core.exceptions import EntityNotFoundError, OperationNotReadyError
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnectionStatus,
    AzureReadinessCheck,
    AzureReadinessStatus,
    AzureRunnerBinding,
    AzureRunnerReadiness,
)
from app.services.azure_connection_service import AzureConnectionService
from app.services.integrations.azure_provider import (
    AzureProviderError,
    AzureRunnerInspection,
)


class AzureRunnerBindingStorePort(Protocol):
    def get_for_organization(
        self, organization_id: UUID
    ) -> AzureRunnerBinding | None: ...
    def save(
        self, binding: AzureRunnerBinding, actor_user_id: UUID
    ) -> AzureRunnerBinding: ...


class AzureRunnerInspectorPort(Protocol):
    def inspect_runner(self, connection, binding) -> AzureRunnerInspection: ...


_RESOURCE_SUFFIXES = {
    "environment": ("microsoft.app", "managedenvironments"),
    "job": ("microsoft.app", "jobs"),
    "registry": ("microsoft.containerregistry", "registries"),
    "identity": ("microsoft.managedidentity", "userassignedidentities"),
}

_CONTROL_ACTIONS = frozenset(
    {
        "microsoft.app/jobs/read",
        "microsoft.app/jobs/start/action",
        "microsoft.app/jobs/executions/read",
        "microsoft.app/jobs/executions/stop/action",
        "microsoft.containerregistry/registries/tasks/read",
        "microsoft.containerregistry/registries/schedulerun/action",
        "microsoft.containerregistry/registries/runs/read",
        "microsoft.containerregistry/registries/runs/cancel/action",
    }
)
_ARTIFACT_DATA_ACTIONS = frozenset(
    {
        "microsoft.storage/storageaccounts/blobservices/containers/blobs/read",
        "microsoft.storage/storageaccounts/blobservices/containers/blobs/write",
        "microsoft.storage/storageaccounts/blobservices/containers/blobs/delete",
    }
)


def _parts(resource_id: str) -> list[str]:
    if not resource_id.startswith("/") or "?" in resource_id or "#" in resource_id:
        raise OperationNotReadyError("Azure runner resource ID is invalid")
    parts = [part for part in resource_id.split("/") if part]
    if len(parts) < 8 or parts[0].casefold() != "subscriptions":
        raise OperationNotReadyError("Azure runner resource ID is invalid")
    if parts[2].casefold() != "resourcegroups" or parts[4].casefold() != "providers":
        raise OperationNotReadyError("Azure runner resource ID is invalid")
    return parts


def _validate_resource(
    resource_id: str,
    subscription_id: str,
    resource_group_name: str,
    kind: str,
) -> None:
    parts = _parts(resource_id)
    if parts[1].casefold() != subscription_id.casefold():
        raise OperationNotReadyError("runner resource subscription mismatch")
    if parts[3].casefold() != resource_group_name.casefold():
        raise OperationNotReadyError("runner resource group mismatch")
    suffix = tuple(part.casefold() for part in parts[5:])
    provider, resource_type = _RESOURCE_SUFFIXES[kind]
    if len(suffix) != 3 or suffix[:2] != (provider, resource_type):
        raise OperationNotReadyError(f"approved Azure {kind} resource ID is invalid")


def _validate_task(binding: AzureRunnerBinding) -> None:
    prefix = f"{binding.acr_registry_resource_id.rstrip('/')}/tasks/".casefold()
    if not binding.acr_task_resource_id.casefold().startswith(prefix):
        raise OperationNotReadyError("approved ACR Task is outside the registry")
    if len(_parts(binding.acr_task_resource_id)) != 10:
        raise OperationNotReadyError("approved ACR Task resource ID is invalid")


def _validate_blob(binding: AzureRunnerBinding) -> None:
    parts = _parts(binding.blob_container_resource_id)
    suffix = tuple(part.casefold() for part in parts[5:])
    if (
        len(suffix) != 7
        or suffix[0:2] != ("microsoft.storage", "storageaccounts")
        or suffix[3:5] != ("blobservices", "default")
        or suffix[5] != "containers"
    ):
        raise OperationNotReadyError("approved Blob container resource ID is invalid")


def _allows(granted: frozenset[str], required: frozenset[str]) -> bool:
    return all(
        any(fnmatchcase(action, pattern) for pattern in granted)
        for action in required
    )


def _properties(inspection: AzureRunnerInspection, resource_id: str) -> dict:
    resource = inspection.resources[resource_id.casefold()]
    properties = resource.get("properties", {})
    return properties if isinstance(properties, dict) else {}


def _memory_mib(value: object) -> int:
    memory = str(value).casefold()
    try:
        if memory.endswith("gi"):
            return int(float(memory.removesuffix("gi")) * 1024)
        if memory.endswith("mi"):
            return int(float(memory.removesuffix("mi")))
    except ValueError:
        pass
    return -1


class AzureRunnerBindingService:
    def __init__(
        self,
        store: AzureRunnerBindingStorePort,
        connections: AzureConnectionService,
        inspector: AzureRunnerInspectorPort,
        *,
        execution_enabled: bool,
    ) -> None:
        self._store = store
        self._connections = connections
        self._inspector = inspector
        self._execution_enabled = execution_enabled

    def get(self, organization_id: UUID) -> AzureRunnerBinding:
        binding = self._store.get_for_organization(organization_id)
        if binding is None:
            raise EntityNotFoundError("Azure runner binding", organization_id)
        return binding

    def configure(
        self,
        *,
        organization_id: UUID,
        actor_user_id: UUID,
        **values,
    ) -> AzureRunnerBinding:
        connection = self._connections.get(organization_id, values["connection_id"])
        if connection.status is not AzureConnectionStatus.CONNECTED:
            raise OperationNotReadyError("Azure runner connection is not validated")
        if connection.authentication_method is AzureAuthenticationMethod.AZURE_CLI:
            raise OperationNotReadyError(
                "Azure CLI identities cannot be bound for runner execution"
            )
        if (
            connection.default_subscription_id
            and connection.default_subscription_id.casefold()
            != values["subscription_id"].strip().casefold()
        ):
            raise OperationNotReadyError(
                "runner subscription does not match the Azure connection"
            )
        current = self._store.get_for_organization(organization_id)
        now = datetime.now(UTC)
        binding = AzureRunnerBinding(
            id=current.id if current else uuid4(),
            organization_id=organization_id,
            created_by_user_id=(
                current.created_by_user_id if current else actor_user_id
            ),
            updated_by_user_id=actor_user_id,
            created_at=current.created_at if current else now,
            updated_at=now,
            **values,
        )
        self._validate(binding)
        return self._store.save(binding, actor_user_id)

    @staticmethod
    def _validate(binding: AzureRunnerBinding) -> None:
        for resource_id, kind in (
            (binding.container_apps_environment_resource_id, "environment"),
            (binding.container_apps_job_resource_id, "job"),
            (binding.acr_registry_resource_id, "registry"),
            (binding.control_plane_identity_resource_id, "identity"),
            (binding.workload_identity_resource_id, "identity"),
        ):
            _validate_resource(
                resource_id,
                binding.subscription_id,
                binding.resource_group_name,
                kind,
            )
        _validate_task(binding)
        _validate_blob(binding)
        allowlist = {item.casefold() for item in binding.allowed_resource_ids}
        required = {item.casefold() for item in binding.required_resource_ids}
        if allowlist != required:
            raise OperationNotReadyError(
                "runner allowlist must exactly match the bound Azure resources"
            )

    def readiness(self, organization_id: UUID) -> AzureRunnerReadiness:
        binding = self.get(organization_id)
        connection = self._connections.get(organization_id, binding.connection_id)
        checks = [
            AzureReadinessCheck(
                "binding",
                AzureReadinessStatus.CONFIGURED,
                "Organization binding and exact resource allowlist are configured",
            )
        ]
        checks.append(
            AzureReadinessCheck(
                "execution_disabled",
                (
                    AzureReadinessStatus.READ_ONLY_VERIFIED
                    if not self._execution_enabled and not binding.execution_enabled
                    else AzureReadinessStatus.BLOCKED
                ),
                (
                    "Azure runner execution remains disabled"
                    if not self._execution_enabled and not binding.execution_enabled
                    else "Azure runner execution must remain disabled during readiness"
                ),
            )
        )
        if connection.status is not AzureConnectionStatus.CONNECTED:
            checks.append(
                AzureReadinessCheck(
                    "connection",
                    AzureReadinessStatus.BLOCKED,
                    "Authorized Azure connection is not validated",
                )
            )
            return self._result(binding, checks)
        if connection.authentication_method is AzureAuthenticationMethod.AZURE_CLI:
            checks.append(
                AzureReadinessCheck(
                    "execution_identity",
                    AzureReadinessStatus.BLOCKED,
                    "Azure CLI identity is forbidden for runner execution",
                )
            )
            return self._result(binding, checks)
        try:
            inspection = self._inspector.inspect_runner(connection, binding)
        except AzureProviderError as exc:
            checks.append(
                AzureReadinessCheck(
                    "azure_read_only_inspection",
                    (
                        AzureReadinessStatus.NOT_VERIFIED
                        if exc.access_denied
                        else AzureReadinessStatus.BLOCKED
                    ),
                    exc.safe_message,
                )
            )
            return self._result(binding, checks)
        self._resource_checks(binding, connection.client_id, inspection, checks)
        return self._result(binding, checks)

    @staticmethod
    def _resource_checks(binding, connection_client_id, inspection, checks) -> None:
        job = _properties(inspection, binding.container_apps_job_resource_id)
        environment = _properties(
            inspection, binding.container_apps_environment_resource_id
        )
        registry = _properties(inspection, binding.acr_registry_resource_id)
        task = _properties(inspection, binding.acr_task_resource_id)
        container = _properties(inspection, binding.blob_container_resource_id)
        blob_id = binding.blob_container_resource_id
        storage_account_id = blob_id[: blob_id.casefold().index("/blobservices/")]
        storage = _properties(inspection, storage_account_id)
        control_identity = _properties(
            inspection, binding.control_plane_identity_resource_id
        )
        checks.append(
            AzureReadinessCheck(
                "resources_exist",
                AzureReadinessStatus.READ_ONLY_VERIFIED,
                "All allowlisted runner resources were read from Azure",
            )
        )
        identity_matches = (
            str(control_identity.get("clientId", "")).casefold()
            == str(connection_client_id or "").casefold()
            and binding.workload_identity_resource_id.casefold()
            in {
                str(item).casefold()
                for item in (job.get("identity", {}) or {}).get(
                    "userAssignedIdentities", {}
                )
            }
        )
        checks.append(
            AzureReadinessCheck(
                "identity_configuration",
                AzureReadinessStatus.READ_ONLY_VERIFIED
                if identity_matches
                else AzureReadinessStatus.BLOCKED,
                "Control-plane and Job workload identities match the binding"
                if identity_matches
                else "Azure identity configuration does not match the binding",
            )
        )
        configuration = job.get("configuration", {}) or {}
        template = job.get("template", {}) or {}
        containers = template.get("containers", []) or []
        resources = containers[0].get("resources", {}) if len(containers) == 1 else {}
        memory_mib = _memory_mib(resources.get("memory"))
        job_matches = (
            str(job.get("environmentId", "")).casefold()
            == binding.container_apps_environment_resource_id.casefold()
            and configuration.get("triggerType") == "Manual"
            and configuration.get("replicaTimeout") == binding.timeout_seconds
            and len(containers) == 1
            and str(containers[0].get("image", "")).casefold()
            == binding.runner_image.casefold()
            and int(float(resources.get("cpu", -1)) * 1000) == binding.cpu_millis
            and memory_mib == binding.memory_mib
        )
        checks.append(
            AzureReadinessCheck(
                "job_configuration",
                AzureReadinessStatus.READ_ONLY_VERIFIED
                if job_matches
                else AzureReadinessStatus.BLOCKED,
                "Manual Job image and resource/time limits match the binding"
                if job_matches
                else "Azure Job configuration or limits do not match the binding",
            )
        )
        registry_task_ok = (
            registry.get("provisioningState") == "Succeeded"
            and task.get("status") == "Enabled"
        )
        checks.append(
            AzureReadinessCheck(
                "registry_and_task",
                AzureReadinessStatus.READ_ONLY_VERIFIED
                if registry_task_ok
                else AzureReadinessStatus.BLOCKED,
                "Approved registry and ACR Task are available"
                if registry_task_ok
                else "Approved registry or ACR Task is unavailable",
            )
        )
        checks.append(
            AzureReadinessCheck(
                "blob_privacy",
                AzureReadinessStatus.READ_ONLY_VERIFIED
                if container.get("publicAccess") == "None"
                else AzureReadinessStatus.BLOCKED,
                "Artifact Blob container is private"
                if container.get("publicAccess") == "None"
                else "Artifact Blob container permits public access",
            )
        )
        network_ok = (
            bool(
                (environment.get("vnetConfiguration") or {}).get(
                    "infrastructureSubnetId"
                )
            )
            and registry.get("publicNetworkAccess") == "Disabled"
            and storage.get("publicNetworkAccess") == "Disabled"
            and (storage.get("networkAcls") or {}).get("defaultAction") == "Deny"
            and storage.get("allowSharedKeyAccess") is False
        )
        checks.append(
            AzureReadinessCheck(
                "network_security",
                AzureReadinessStatus.READ_ONLY_VERIFIED
                if network_ok
                else AzureReadinessStatus.BLOCKED,
                "Runner environment is VNet-integrated and registry/storage "
                "public access is disabled"
                if network_ok
                else "Runner network boundary is not private and restricted",
            )
        )
        checks.append(
            AzureReadinessCheck(
                "control_plane_rbac",
                AzureReadinessStatus.READ_ONLY_VERIFIED
                if _allows(inspection.control_plane_actions, _CONTROL_ACTIONS)
                else AzureReadinessStatus.BLOCKED,
                "Required Job and ACR control-plane actions are assigned"
                if _allows(inspection.control_plane_actions, _CONTROL_ACTIONS)
                else "Required Job or ACR RBAC actions are missing",
            )
        )
        artifact_rbac = _allows(
            inspection.workload_data_actions, _ARTIFACT_DATA_ACTIONS
        )
        checks.append(
            AzureReadinessCheck(
                "artifact_access",
                AzureReadinessStatus.READ_ONLY_VERIFIED
                if artifact_rbac
                else AzureReadinessStatus.BLOCKED,
                "Artifact capability is supported by scoped Blob data actions; "
                "no write probe was made"
                if artifact_rbac
                else "Required scoped Blob data actions are missing",
            )
        )
        logs_configured = (
            (environment.get("appLogsConfiguration") or {}).get("destination")
            == "log-analytics"
        )
        checks.append(
            AzureReadinessCheck(
                "monitoring",
                AzureReadinessStatus.READ_ONLY_VERIFIED
                if logs_configured
                else AzureReadinessStatus.BLOCKED,
                "Container Apps logs are routed to Log Analytics"
                if logs_configured
                else "Container Apps Log Analytics routing is missing",
            )
        )
        checks.extend(
            (
                AzureReadinessCheck(
                    "non_root_image",
                    AzureReadinessStatus.NOT_VERIFIED,
                    "ARM metadata cannot prove the image runs as non-root; "
                    "verify image metadata and runtime policy",
                ),
                AzureReadinessCheck(
                    "retention",
                    AzureReadinessStatus.NOT_VERIFIED,
                    "Log and artifact retention require separate policy review",
                ),
                AzureReadinessCheck(
                    "ephemeral_workspace",
                    AzureReadinessStatus.NOT_VERIFIED,
                    "ARM Job metadata does not prove workspace disposal "
                    "between executions",
                ),
            )
        )

    @staticmethod
    def _result(binding, checks) -> AzureRunnerReadiness:
        statuses = {check.status for check in checks}
        if AzureReadinessStatus.BLOCKED in statuses:
            status = AzureReadinessStatus.BLOCKED
        elif AzureReadinessStatus.NOT_VERIFIED in statuses:
            status = AzureReadinessStatus.NOT_VERIFIED
        elif AzureReadinessStatus.READ_ONLY_VERIFIED in statuses:
            status = AzureReadinessStatus.READ_ONLY_VERIFIED
        else:
            status = AzureReadinessStatus.CONFIGURED
        return AzureRunnerReadiness(
            binding_id=binding.id,
            organization_id=binding.organization_id,
            status=status,
            execution_enabled=False,
            checked_at=datetime.now(UTC),
            checks=tuple(checks),
        )
