"""Read-only Azure Resource Manager authentication and discovery."""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Protocol

import httpx
from azure.core.credentials import TokenCredential
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import (
    AzureCliCredential,
    ClientSecretCredential,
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
    def container_app_jobs(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]: ...
    def managed_identities(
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
        cli_process_timeout_seconds: int = 10,
        federated_token_file: str | None,
        service_principal_client_id: str | None = None,
        client_secret_file: str | None = None,
    ) -> None:
        self._client = client
        self._endpoint = management_endpoint.rstrip("/")
        self._allow_local_cli = allow_local_cli
        self._cli_process_timeout_seconds = cli_process_timeout_seconds
        self._federated_token_file = federated_token_file
        self._service_principal_client_id = (service_principal_client_id or "").strip()
        self._client_secret_file = (client_secret_file or "").strip()
        self._token_cache: dict[tuple[str, str, str, str], tuple[str, int]] = {}
        self._token_cache_lock = threading.Lock()

    def _client_secret(self) -> str:
        if not self._client_secret_file:
            raise AzureProviderError(
                "CLIENT_SECRET_FILE_MISSING",
                "The service principal Docker secret is not configured",
                access_denied=True,
            )
        try:
            secret = Path(self._client_secret_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise AzureProviderError(
                "CLIENT_SECRET_UNAVAILABLE",
                "The service principal Docker secret is unavailable",
                access_denied=True,
            ) from exc
        if not secret:
            raise AzureProviderError(
                "CLIENT_SECRET_EMPTY",
                "The service principal Docker secret is empty",
                access_denied=True,
            )
        return secret

    def _azure_cli_token(
        self, connection: AzureConnection, audience: str | None = None
    ) -> str:
        """Acquire a CLI token without the Windows ``az.cmd`` pipe deadlock.

        Azure Identity launches ``az.cmd`` with stdout/stderr pipes on Windows.
        When the CLI's Python child stalls, the wrapper timeout can leave that child
        holding the pipes, so discovery never returns.  Invoking the installed CLI
        entry point directly with file-backed output makes the timeout deterministic.
        """
        az_command = shutil.which("az.cmd" if sys.platform.startswith("win") else "az")
        if not az_command:
            raise AzureProviderError(
                "AZURE_CLI_UNAVAILABLE",
                "Azure CLI is not installed or is not available on PATH",
                access_denied=True,
            )
        command = [
            az_command,
            "account",
            "get-access-token",
            "--output",
            "json",
            "--resource",
            (audience or self._endpoint).rstrip("/"),
            "--tenant",
            connection.tenant_id,
        ]
        if sys.platform.startswith("win"):
            cli_python = Path(az_command).resolve().parent.parent / "python.exe"
            if cli_python.is_file():
                command = [
                    str(cli_python),
                    "-I",
                    "-X",
                    "utf8",
                    "-B",
                    "-m",
                    "azure.cli",
                    *command[1:],
                ]
        try:
            with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
                completed = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout,
                    stderr=stderr,
                    timeout=self._cli_process_timeout_seconds,
                    check=False,
                )
                if completed.returncode:
                    raise AzureProviderError(
                        "AZURE_AUTHENTICATION_FAILED",
                        "Azure CLI could not obtain a token for the configured tenant",
                        access_denied=True,
                    )
                stdout.seek(0)
                payload = json.load(stdout)
        except subprocess.TimeoutExpired as exc:
            raise AzureProviderError(
                "AZURE_CLI_TIMEOUT",
                "Azure CLI token acquisition exceeded the configured timeout",
                access_denied=True,
            ) from exc
        except (OSError, ValueError, TypeError) as exc:
            raise AzureProviderError(
                "AZURE_AUTHENTICATION_FAILED",
                "Azure CLI returned an invalid authentication response",
                access_denied=True,
            ) from exc
        token = payload.get("accessToken") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            raise AzureProviderError(
                "AZURE_AUTHENTICATION_FAILED",
                "Azure CLI did not return an access token",
                access_denied=True,
            )
        return token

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
            if (
                self._service_principal_client_id
                and connection.client_id == self._service_principal_client_id
            ):
                credential = ClientSecretCredential(
                    tenant_id=connection.tenant_id,
                    client_id=connection.client_id,
                    client_secret=self._client_secret(),
                )
            elif not self._federated_token_file:
                raise AzureProviderError(
                    "FEDERATED_TOKEN_FILE_MISSING",
                    "The workload identity token file is not configured",
                )
            else:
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

    def _connection_token(
        self, connection: AzureConnection, audience: str | None = None
    ) -> str:
        audience = (audience or self._endpoint).rstrip("/")
        if connection.authentication_method is AzureAuthenticationMethod.AZURE_CLI:
            if not self._allow_local_cli:
                raise AzureProviderError(
                    "LOCAL_CLI_DISABLED",
                    "Local Azure CLI authentication is disabled on this server",
                )
            return self._azure_cli_token(connection, audience)
        cache_key = (
            connection.authentication_method.value,
            connection.tenant_id,
            connection.client_id or "",
            audience,
        )
        with self._token_cache_lock:
            cached = self._token_cache.get(cache_key)
            if cached and cached[1] > int(time.time()) + 60:
                return cached[0]
            if (
                connection.authentication_method
                is AzureAuthenticationMethod.WORKLOAD_IDENTITY
                and self._service_principal_client_id
                and connection.client_id == self._service_principal_client_id
            ):
                token, expires_on = self._service_principal_token(connection, audience)
                self._token_cache[cache_key] = (token, expires_on)
                return token
            with self._credential(connection) as credential:
                try:
                    token = credential.get_token(f"{audience}/.default")
                except (
                    ClientAuthenticationError,
                    CredentialUnavailableError,
                ) as exc:
                    raise AzureProviderError(
                        "AZURE_AUTHENTICATION_FAILED",
                        "Azure rejected or could not obtain the configured "
                        "workload identity",
                        access_denied=True,
                    ) from exc
            self._token_cache[cache_key] = (token.token, token.expires_on)
            return token.token

    def _service_principal_token(
        self, connection: AzureConnection, audience: str | None = None
    ) -> tuple[str, int]:
        audience = (audience or self._endpoint).rstrip("/")
        try:
            response = self._client.post(
                f"https://login.microsoftonline.com/{connection.tenant_id}/"
                "oauth2/v2.0/token",
                data={
                    "client_id": connection.client_id,
                    "client_secret": self._client_secret(),
                    "scope": f"{audience}/.default",
                    "grant_type": "client_credentials",
                },
            )
        except httpx.HTTPError as exc:
            raise AzureProviderError(
                "AZURE_AUTHENTICATION_FAILED",
                "Microsoft identity did not respond to service principal "
                "authentication",
                access_denied=True,
            ) from exc
        if response.status_code != 200:
            raise AzureProviderError(
                "AZURE_AUTHENTICATION_FAILED",
                "Azure rejected the configured service principal credential",
                access_denied=True,
            )
        try:
            payload = response.json()
            token = payload["access_token"]
            expires_in = int(payload["expires_in"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AzureProviderError(
                "AZURE_AUTHENTICATION_FAILED",
                "Microsoft identity returned an invalid authentication response",
                access_denied=True,
            ) from exc
        if not isinstance(token, str) or not token:
            raise AzureProviderError(
                "AZURE_AUTHENTICATION_FAILED",
                "Microsoft identity returned an invalid authentication response",
                access_denied=True,
            )
        return token, int(time.time()) + expires_in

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
        token = self._connection_token(connection)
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
            except httpx.TimeoutException as exc:
                raise AzureProviderError(
                    "AZURE_REQUEST_TIMEOUT",
                    "Azure Resource Manager exceeded the configured request timeout",
                ) from exc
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
        token = self._connection_token(connection)
        url = path if path.startswith("https://") else f"{self._endpoint}{path}"
        try:
            response = self._client.get(
                url,
                params={"api-version": api_version},
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.TimeoutException as exc:
            raise AzureProviderError(
                "AZURE_REQUEST_TIMEOUT",
                "Azure Resource Manager exceeded the configured request timeout",
            ) from exc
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

    def get_resource(
        self,
        connection: AzureConnection,
        resource_id: str,
        api_version: str,
    ) -> dict[str, Any]:
        """Read one ARM resource using the connection's tenant credential."""
        return self._get(connection, resource_id, api_version)

    def query_logs(
        self,
        connection: AzureConnection,
        workspace_id: str,
        query: str,
        timespan: str,
    ) -> dict[str, Any]:
        """Run one read-only Log Analytics query for an authorized connection."""
        endpoint = "https://api.loganalytics.azure.com"
        # The query endpoint and Microsoft Entra resource audience differ.
        token = self._connection_token(connection, "https://api.loganalytics.io")
        try:
            response = self._client.post(
                f"{endpoint}/v1/workspaces/{workspace_id}/query",
                headers={"Authorization": f"Bearer {token}"},
                json={"query": query, "timespan": timespan},
            )
        except httpx.TimeoutException as exc:
            raise AzureProviderError(
                "AZURE_LOG_QUERY_TIMEOUT",
                "Azure Log Analytics query exceeded the configured request timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise AzureProviderError(
                "AZURE_LOGS_UNAVAILABLE",
                "Azure Log Analytics is currently unavailable",
            ) from exc
        if response.status_code >= 400:
            raise self._safe_error(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise AzureProviderError(
                "AZURE_INVALID_LOG_RESPONSE",
                "Azure Log Analytics returned an invalid response",
            ) from exc
        if not isinstance(payload, dict):
            raise AzureProviderError(
                "AZURE_INVALID_LOG_RESPONSE",
                "Azure Log Analytics returned an invalid response",
            )
        return payload

    def query_metrics(
        self,
        connection: AzureConnection,
        resource_id: str,
        metric_names: tuple[str, ...],
        timespan: str,
        interval: str = "PT1M",
    ) -> dict[str, Any]:
        """Read bounded Azure Monitor metrics for one pre-authorized resource."""
        token = self._connection_token(connection)
        try:
            response = self._client.get(
                f"{self._endpoint}{resource_id}/providers/microsoft.insights/metrics",
                params={
                    "api-version": "2023-10-01",
                    "metricnamespace": "Microsoft.App/containerapps",
                    "metricnames": ",".join(metric_names),
                    "timespan": timespan,
                    "interval": interval,
                    "aggregation": "Average,Total,Maximum",
                },
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.TimeoutException as exc:
            raise AzureProviderError(
                "AZURE_METRICS_TIMEOUT",
                "Azure Monitor metrics query exceeded the configured timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise AzureProviderError(
                "AZURE_METRICS_UNAVAILABLE",
                "Azure Monitor metrics are currently unavailable",
            ) from exc
        if response.status_code >= 400:
            raise self._safe_error(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise AzureProviderError(
                "AZURE_INVALID_METRICS_RESPONSE",
                "Azure Monitor returned an invalid metrics response",
            ) from exc
        if not isinstance(payload, dict):
            raise AzureProviderError(
                "AZURE_INVALID_METRICS_RESPONSE",
                "Azure Monitor returned an invalid metrics response",
            )
        return payload

    def list_resources(
        self,
        connection: AzureConnection,
        resource_id: str,
        api_version: str,
    ) -> list[dict[str, Any]]:
        """Read an ARM resource collection, including safe pagination."""
        return self._list(connection, resource_id, api_version)

    def write_resource(
        self,
        connection: AzureConnection,
        method: str,
        resource_id: str,
        api_version: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Perform an explicitly authorized ARM mutation.

        Callers must validate tenant ownership and the exact resource ID before
        reaching this transport. Only methods required by the CD adapter are
        accepted, which prevents this discovery client becoming a generic proxy.
        """
        normalized_method = method.upper()
        if normalized_method not in {"PATCH", "POST"}:
            raise AzureProviderError(
                "AZURE_METHOD_NOT_ALLOWED",
                "The requested Azure operation is not supported",
            )
        normalized_id = resource_id.strip()
        if not normalized_id.startswith("/subscriptions/"):
            raise AzureProviderError(
                "AZURE_RESOURCE_ID_INVALID",
                "The Azure resource ID is invalid",
            )
        token = self._connection_token(connection)
        try:
            response = self._client.request(
                normalized_method,
                f"{self._endpoint}{normalized_id}",
                params={"api-version": api_version},
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )
        except httpx.TimeoutException as exc:
            raise AzureProviderError(
                "AZURE_REQUEST_TIMEOUT",
                "Azure Resource Manager exceeded the configured request timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise AzureProviderError(
                "AZURE_UNAVAILABLE",
                "Azure Resource Manager is currently unavailable",
            ) from exc
        if response.status_code >= 400:
            raise self._safe_error(response)
        operation_location = response.headers.get(
            "Azure-AsyncOperation"
        ) or response.headers.get("Location")
        if response.status_code == 204 or not response.content:
            return (
                {"_operation_location": operation_location}
                if operation_location
                else {}
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise AzureProviderError(
                "AZURE_INVALID_RESPONSE",
                "Azure Resource Manager returned an invalid response",
            ) from exc
        if not isinstance(body, dict):
            raise AzureProviderError(
                "AZURE_INVALID_RESPONSE",
                "Azure Resource Manager returned an invalid resource",
            )
        if operation_location:
            body["_operation_location"] = operation_location
        return body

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
        discovered = list(
            self._resources(
                connection,
                subscription_id,
                "providers/Microsoft.App/managedEnvironments",
                "2024-03-01",
                "Microsoft.App/managedEnvironments",
                ("provisioningState", "staticIp"),
            )
        )
        known = {item.id.casefold() for item in discovered}
        for app in self.container_apps(connection, subscription_id):
            environment_id = str(
                app.properties.get("environmentId")
                or app.properties.get("managedEnvironmentId")
                or ""
            ).strip()
            parts = [part for part in environment_id.split("/") if part]
            authorized_reference = (
                len(parts) == 8
                and parts[0].casefold() == "subscriptions"
                and parts[1].casefold() == subscription_id.casefold()
                and parts[2].casefold() == "resourcegroups"
                and parts[4].casefold() == "providers"
                and parts[5].casefold() == "microsoft.app"
                and parts[6].casefold() == "managedenvironments"
            )
            if not authorized_reference or environment_id.casefold() in known:
                continue
            try:
                row = self._get(connection, environment_id, "2024-03-01")
            except AzureProviderError as exc:
                if exc.access_denied:
                    continue
                raise
            resource_id = str(row.get("id") or environment_id)
            properties = row.get("properties")
            discovered.append(
                AzureResource(
                    id=resource_id,
                    name=str(row.get("name") or parts[-1]),
                    resource_type=str(
                        row.get("type") or "Microsoft.App/managedEnvironments"
                    ),
                    location=(
                        str(row.get("location")) if row.get("location") else None
                    ),
                    resource_group=self._resource_group(resource_id),
                    subscription_id=self._subscription(resource_id) or subscription_id,
                    properties={
                        name: properties.get(name)
                        for name in ("provisioningState", "staticIp")
                        if isinstance(properties, dict)
                        and isinstance(properties.get(name), (str, bool, int))
                    },
                )
            )
            known.add(resource_id.casefold())
        return tuple(discovered)

    def container_app_jobs(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        return self._resources(
            connection,
            subscription_id,
            "providers/Microsoft.App/jobs",
            "2025-07-01",
            "Microsoft.App/jobs",
            ("provisioningState", "environmentId"),
        )

    def managed_identities(
        self, connection: AzureConnection, subscription_id: str
    ) -> tuple[AzureResource, ...]:
        return self._resources(
            connection,
            subscription_id,
            "providers/Microsoft.ManagedIdentity/userAssignedIdentities",
            "2023-01-31",
            "Microsoft.ManagedIdentity/userAssignedIdentities",
            ("clientId", "principalId", "tenantId"),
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
                    and not any(fnmatchcase(action, item) for item in denied_actions)
                )
                data_actions.update(
                    action
                    for action in _RUNNER_DATA_ACTIONS
                    if any(fnmatchcase(action, item) for item in allowed_data_actions)
                    and not any(
                        fnmatchcase(action, item) for item in denied_data_actions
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
