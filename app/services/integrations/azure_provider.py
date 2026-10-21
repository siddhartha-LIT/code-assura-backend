"""Read-only Azure Resource Manager authentication and discovery."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any, Protocol

import httpx
from azure.core.credentials import TokenCredential
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import (
    AzureCliCredential,
    CredentialUnavailableError,
    ManagedIdentityCredential,
    WorkloadIdentityCredential,
)

from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnection,
    AzureResource,
    AzureRunnerBinding,
)

_RUNNER_CONTROL_ACTIONS = frozenset(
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
_RUNNER_DATA_ACTIONS = frozenset(
    {
        "microsoft.storage/storageaccounts/blobservices/containers/blobs/read",
        "microsoft.storage/storageaccounts/blobservices/containers/blobs/write",
        "microsoft.storage/storageaccounts/blobservices/containers/blobs/delete",
    }
)


@dataclass(frozen=True, slots=True)
class AzureRunnerInspection:
    resources: dict[str, dict[str, Any]]
    control_plane_actions: frozenset[str]
    workload_data_actions: frozenset[str]


class AzureProviderError(RuntimeError):
    def __init__(self, code: str, message: str, *, access_denied: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message
        self.access_denied = access_denied


class AzureDiscoveryPort(Protocol):
    def subscriptions(
        self, connection: AzureConnection
    ) -> tuple[AzureResource, ...]: ...
    def resource_groups(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]: ...
    def registries(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]: ...
    def container_apps(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]: ...
    def container_app_environments(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]: ...
    def inspect_runner(
        self, connection: AzureConnection, binding: AzureRunnerBinding
    ) -> AzureRunnerInspection: ...


class AzureRestDiscovery:
    def __init__(
        self,
        client: httpx.Client,
        *,
        management_endpoint: str,
        allow_local_cli: bool,
        federated_token_file: str | None,
    ) -> None:
        self._client = client
        self._endpoint = management_endpoint.rstrip("/")
        self._allow_local_cli = allow_local_cli
        self._federated_token_file = federated_token_file

    @contextmanager
    def _credential(self, connection: AzureConnection) -> Iterator[TokenCredential]:
        credential: TokenCredential
        if connection.authentication_method is AzureAuthenticationMethod.AZURE_CLI:
            if not self._allow_local_cli:
                raise AzureProviderError(
                    "LOCAL_CLI_DISABLED",
                    "Local Azure CLI authentication is disabled on this server",
                )
            credential = AzureCliCredential(tenant_id=connection.tenant_id)
        elif (
            connection.authentication_method
            is AzureAuthenticationMethod.WORKLOAD_IDENTITY
        ):
            if not self._federated_token_file:
                raise AzureProviderError(
                    "FEDERATED_TOKEN_FILE_MISSING",
                    "The workload identity token file is not configured",
                )
            credential = WorkloadIdentityCredential(
                tenant_id=connection.tenant_id,
                client_id=connection.client_id,
                token_file_path=self._federated_token_file,
            )
        else:
            credential = ManagedIdentityCredential(client_id=connection.client_id)
        try:
            yield credential
        finally:
            credential.close()

    def _access_token(self, credential: TokenCredential) -> str:
        try:
            return credential.get_token(f"{self._endpoint}/.default").token
        except (ClientAuthenticationError, CredentialUnavailableError) as exc:
            raise AzureProviderError(
                "AZURE_AUTHENTICATION_FAILED",
                "Azure rejected or could not obtain the configured workload identity",
                access_denied=True,
            ) from exc

    @staticmethod
    def _safe_error(response: httpx.Response) -> AzureProviderError:
        code = "AZURE_API_ERROR"
        message = "Azure Resource Manager could not complete the request"
        try:
            error = response.json().get("error", {})
            raw_code = error.get("code")
            raw_message = error.get("message")
            if isinstance(raw_code, str) and raw_code:
                code = raw_code[:100]
            if isinstance(raw_message, str) and raw_message:
                message = " ".join(raw_message.split())[:500]
        except (TypeError, ValueError):
            pass
        return AzureProviderError(
            code,
            message,
            access_denied=response.status_code in {401, 403},
        )

    def _list(
        self,
        connection: AzureConnection,
        path: str,
        api_version: str,
    ) -> list[dict[str, Any]]:
        with self._credential(connection) as credential:
            token = self._access_token(credential)
            url = path if path.startswith("https://") else f"{self._endpoint}{path}"
            params: dict[str, str] | None = {"api-version": api_version}
            values: list[dict[str, Any]] = []
            for _ in range(100):
                try:
                    response = self._client.get(
                        url,
                        params=params,
                        headers={"Authorization": f"Bearer {token}"},
                    )
                except httpx.HTTPError as exc:
                    raise AzureProviderError(
                        "AZURE_UNAVAILABLE",
                        "Azure Resource Manager is currently unavailable",
                    ) from exc
                if response.status_code >= 400:
                    raise self._safe_error(response)
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise AzureProviderError(
                        "AZURE_INVALID_RESPONSE",
                        "Azure Resource Manager returned an invalid response",
                    ) from exc
                batch = payload.get("value", [])
                if not isinstance(batch, list):
                    raise AzureProviderError(
                        "AZURE_INVALID_RESPONSE",
                        "Azure Resource Manager returned an invalid resource list",
                    )
                values.extend(item for item in batch if isinstance(item, dict))
                next_link = payload.get("nextLink")
                if not isinstance(next_link, str) or not next_link:
                    return values
                if not next_link.startswith(f"{self._endpoint}/"):
                    raise AzureProviderError(
                        "AZURE_INVALID_RESPONSE",
                        "Azure Resource Manager returned an unsafe pagination link",
                    )
                url = next_link
                params = None
            raise AzureProviderError(
                "AZURE_PAGINATION_LIMIT",
                "Azure returned too many paginated responses",
            )

    def _get(
        self,
        connection: AzureConnection,
        path: str,
        api_version: str,
    ) -> dict[str, Any]:
        with self._credential(connection) as credential:
            token = self._access_token(credential)
            url = path if path.startswith("https://") else f"{self._endpoint}{path}"
            try:
                response = self._client.get(
                    url,
                    params={"api-version": api_version},
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.HTTPError as exc:
                raise AzureProviderError(
                    "AZURE_UNAVAILABLE",
                    "Azure Resource Manager is currently unavailable",
                ) from exc
            if response.status_code >= 400:
                raise self._safe_error(response)
            try:
                payload = response.json()
            except ValueError as exc:
                raise AzureProviderError(
                    "AZURE_INVALID_RESPONSE",
                    "Azure Resource Manager returned an invalid response",
                ) from exc
            if not isinstance(payload, dict):
                raise AzureProviderError(
                    "AZURE_INVALID_RESPONSE",
                    "Azure Resource Manager returned an invalid resource",
                )
            return payload

    @staticmethod
    def _resource_group(resource_id: str) -> str | None:
        parts = resource_id.split("/")
        try:
            index = next(
                i for i, part in enumerate(parts) if part.casefold() == "resourcegroups"
            )
        except StopIteration:
            return None
        return parts[index + 1] if index + 1 < len(parts) else None

    @staticmethod
    def _subscription(resource_id: str) -> str | None:
        parts = resource_id.split("/")
        try:
            index = next(
                i for i, part in enumerate(parts) if part.casefold() == "subscriptions"
            )
        except StopIteration:
            return None
        return parts[index + 1] if index + 1 < len(parts) else None

    def subscriptions(self, connection: AzureConnection) -> tuple[AzureResource, ...]:
        rows = self._list(connection, "/subscriptions", "2022-12-01")
        return tuple(
            AzureResource(
                id=str(row.get("subscriptionId") or row.get("id") or ""),
                name=str(row.get("displayName") or row.get("subscriptionId") or ""),
                resource_type="Microsoft.Resources/subscriptions",
                subscription_id=str(row.get("subscriptionId") or "") or None,
                properties={"state": str(row.get("state") or "") or None},
            )
            for row in rows
            if row.get("subscriptionId")
        )

    def _resources(
        self,
        connection: AzureConnection,
        subscription_id: str,
        provider_path: str,
        api_version: str,
        resource_type: str,
        property_names: tuple[str, ...] = (),
    ) -> tuple[AzureResource, ...]:
        path = f"/subscriptions/{subscription_id}/{provider_path}"
        rows = self._list(connection, path, api_version)
        resources: list[AzureResource] = []
        for row in rows:
            resource_id = str(row.get("id") or "")
            properties = row.get("properties")
            safe_properties = {
                name: properties.get(name)
                for name in property_names
                if isinstance(properties, dict)
                and isinstance(properties.get(name), (str, bool, int))
            }
            sku = row.get("sku")
            if isinstance(sku, dict) and isinstance(sku.get("name"), str):
                safe_properties["sku"] = sku["name"]
            resources.append(
                AzureResource(
                    id=resource_id,
                    name=str(row.get("name") or ""),
                    resource_type=str(row.get("type") or resource_type),
                    location=str(row.get("location")) if row.get("location") else None,
                    resource_group=self._resource_group(resource_id),
                    subscription_id=self._subscription(resource_id) or subscription_id,
                    properties=safe_properties,
                )
            )
        return tuple(resources)

    def resource_groups(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        return self._resources(
            connection,
            subscription_id,
            "resourcegroups",
            "2021-04-01",
            "Microsoft.Resources/resourceGroups",
            ("provisioningState",),
        )

    def registries(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        return self._resources(
            connection,
            subscription_id,
            "providers/Microsoft.ContainerRegistry/registries",
            "2023-07-01",
            "Microsoft.ContainerRegistry/registries",
            ("loginServer", "adminUserEnabled", "provisioningState"),
        )

    def container_apps(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        return self._resources(
            connection,
            subscription_id,
            "providers/Microsoft.App/containerApps",
            "2024-03-01",
            "Microsoft.App/containerApps",
            (
                "provisioningState",
                "environmentId",
                "managedEnvironmentId",
                "latestRevisionName",
            ),
        )

    def container_app_environments(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        return self._resources(
            connection,
            subscription_id,
            "providers/Microsoft.App/managedEnvironments",
            "2024-03-01",
            "Microsoft.App/managedEnvironments",
            ("provisioningState", "staticIp"),
        )

    @staticmethod
    def _runner_api_version(resource_id: str) -> str:
        normalized = resource_id.casefold()
        if "/microsoft.app/" in normalized:
            return "2024-03-01"
        if "/microsoft.containerregistry/" in normalized:
            return "2019-06-01-preview" if "/tasks/" in normalized else "2023-07-01"
        if "/microsoft.storage/" in normalized:
            return "2023-01-01"
        if "/microsoft.managedidentity/" in normalized:
            return "2023-01-31"
        raise AzureProviderError(
            "UNSUPPORTED_RUNNER_RESOURCE",
            "The runner binding contains an unsupported Azure resource type",
        )

    def _role_permissions(
        self,
        connection: AzureConnection,
        scopes: tuple[str, ...],
        principal_id: str,
    ) -> tuple[set[str], set[str]]:
        actions: set[str] = set()
        data_actions: set[str] = set()
        role_definition_ids: set[str] = set()
        for scope in scopes:
            assignments = self._list(
                connection,
                f"{scope}/providers/Microsoft.Authorization/roleAssignments",
                "2022-04-01",
            )
            for assignment in assignments:
                properties = assignment.get("properties", {})
                if not isinstance(properties, dict):
                    continue
                if (
                    str(properties.get("principalId", "")).casefold()
                    != principal_id.casefold()
                ):
                    continue
                role_id = properties.get("roleDefinitionId")
                if isinstance(role_id, str) and role_id:
                    role_definition_ids.add(role_id)
        for role_id in role_definition_ids:
            definition = self._get(connection, role_id, "2022-04-01")
            properties = definition.get("properties", {})
            permissions = (
                properties.get("permissions", [])
                if isinstance(properties, dict)
                else []
            )
            for permission in permissions if isinstance(permissions, list) else []:
                if not isinstance(permission, dict):
                    continue
                allowed_actions = {
                    str(item).casefold()
                    for item in permission.get("actions", [])
                    if isinstance(item, str)
                }
                denied_actions = {
                    str(item).casefold()
                    for item in permission.get("notActions", [])
                    if isinstance(item, str)
                }
                allowed_data_actions = {
                    str(item).casefold()
                    for item in permission.get("dataActions", [])
                    if isinstance(item, str)
                }
                denied_data_actions = {
                    str(item).casefold()
                    for item in permission.get("notDataActions", [])
                    if isinstance(item, str)
                }
                actions.update(
                    action
                    for action in _RUNNER_CONTROL_ACTIONS
                    if any(fnmatchcase(action, item) for item in allowed_actions)
                    and not any(
                        fnmatchcase(action, item) for item in denied_actions
                    )
                )
                data_actions.update(
                    action
                    for action in _RUNNER_DATA_ACTIONS
                    if any(
                        fnmatchcase(action, item)
                        for item in allowed_data_actions
                    )
                    and not any(
                        fnmatchcase(action, item)
                        for item in denied_data_actions
                    )
                )
        return actions, data_actions

    def inspect_runner(
        self, connection: AzureConnection, binding: AzureRunnerBinding
    ) -> AzureRunnerInspection:
        resources = {
            resource_id.casefold(): self._get(
                connection,
                resource_id,
                self._runner_api_version(resource_id),
            )
            for resource_id in binding.required_resource_ids
        }
        for resource in resources.values():
            properties = resource.get("properties")
            if isinstance(properties, dict) and isinstance(
                resource.get("identity"), dict
            ):
                properties["identity"] = resource["identity"]
        blob_id = binding.blob_container_resource_id
        storage_account_id = blob_id[: blob_id.casefold().index("/blobservices/")]
        resources[storage_account_id.casefold()] = self._get(
            connection, storage_account_id, "2023-01-01"
        )
        control_identity = resources[
            binding.control_plane_identity_resource_id.casefold()
        ]
        workload_identity = resources[binding.workload_identity_resource_id.casefold()]
        control_principal_id = str(
            control_identity.get("properties", {}).get("principalId", "")
        )
        workload_principal_id = str(
            workload_identity.get("properties", {}).get("principalId", "")
        )
        if not control_principal_id or not workload_principal_id:
            raise AzureProviderError(
                "RUNNER_IDENTITY_INVALID",
                "The configured runner identities do not expose principal IDs",
            )
        control_actions, _ = self._role_permissions(
            connection,
            (
                binding.container_apps_job_resource_id,
                binding.acr_registry_resource_id,
                binding.acr_task_resource_id,
            ),
            control_principal_id,
        )
        _, workload_data_actions = self._role_permissions(
            connection,
            (binding.blob_container_resource_id,),
            workload_principal_id,
        )
        return AzureRunnerInspection(
            resources=resources,
            control_plane_actions=frozenset(control_actions),
            workload_data_actions=frozenset(workload_data_actions),
        )
