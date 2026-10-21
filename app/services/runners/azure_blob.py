"""Azure Blob data-plane transport for tenant-scoped durable artifacts."""

import asyncio
from dataclasses import dataclass
from urllib.parse import quote, urlparse

import httpx

from app.core.exceptions import OperationNotReadyError, UpstreamUnavailableError
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnectionStatus,
)
from app.services.azure_connection_service import AzureConnectionService
from app.services.runners.azure import AzureRunnerBinding
from app.services.runners.azure_rest import AzureExecutionCredentialProvider

BLOB_API_VERSION = "2023-11-03"


@dataclass(frozen=True, slots=True)
class AzureBlobPolicy:
    writes_enabled: bool = False
    max_artifact_bytes: int = 104_857_600


class AzureBlobArtifactTransport:
    def __init__(
        self,
        connections: AzureConnectionService,
        binding: AzureRunnerBinding,
        client: httpx.AsyncClient,
        credentials: AzureExecutionCredentialProvider,
        policy: AzureBlobPolicy,
        request_timeout_seconds: float = 30.0,
    ) -> None:
        self._connections = connections
        self._binding = binding
        self._client = client
        self._credentials = credentials
        self._policy = policy
        self._request_timeout = min(max(request_timeout_seconds, 1.0), 120.0)

    def _connection(self):
        connection = self._connections.get(
            self._binding.organization_id, self._binding.connection_id
        )
        if connection.status is not AzureConnectionStatus.CONNECTED:
            raise OperationNotReadyError("Azure artifact connection is not validated")
        if connection.authentication_method is AzureAuthenticationMethod.AZURE_CLI:
            raise OperationNotReadyError(
                "local Azure CLI identity cannot write runner artifacts"
            )
        if connection.client_id != self._binding.workload_identity_client_id:
            raise OperationNotReadyError(
                "artifact identity does not match the organization Azure connection"
            )
        return connection

    def _base(self) -> str:
        raw = (self._binding.blob_account_url or "").rstrip("/")
        parsed = urlparse(raw)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or not parsed.hostname.casefold().endswith(".blob.core.windows.net")
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise OperationNotReadyError("Azure Blob account URL is invalid")
        container = self._binding.blob_container_name or ""
        if not container or not container.replace("-", "").isalnum():
            raise OperationNotReadyError("Azure Blob container is invalid")
        account_name = parsed.hostname.split(".", 1)[0]
        resource_id = self._binding.blob_container_resource_id or ""
        expected_suffix = (
            f"/storageaccounts/{account_name}/blobservices/default/"
            f"containers/{container}"
        ).casefold()
        if (
            f"/subscriptions/{self._binding.subscription_id}/".casefold()
            not in resource_id.casefold()
            or not resource_id.casefold().endswith(expected_suffix)
        ):
            raise OperationNotReadyError(
                "Azure Blob container does not match the organization binding"
            )
        self._binding.require_approved(resource_id)
        return f"{raw}/{quote(container, safe='')}"

    def _object_url(self, object_name: str) -> str:
        required = f"organizations/{self._binding.organization_id}/runs/"
        if not object_name.startswith(required) or ".." in object_name.split("/"):
            raise OperationNotReadyError("cross-tenant artifact path rejected")
        return f"{self._base()}/{quote(object_name, safe='/')}"

    async def _headers(self) -> dict[str, str]:
        connection = self._connection()
        with self._credentials.credential(connection) as credential:
            token = (
                await asyncio.to_thread(
                    credential.get_token, "https://storage.azure.com/.default"
                )
            ).token
        return {
            "Authorization": f"Bearer {token}",
            "x-ms-version": BLOB_API_VERSION,
        }

    @staticmethod
    def _check(response: httpx.Response, expected: tuple[int, ...]) -> None:
        if response.status_code not in expected:
            raise UpstreamUnavailableError(
                f"Azure Blob request failed with HTTP {response.status_code}"
            )

    async def validate_container(self) -> None:
        headers = await self._headers()
        response = await self._client.get(
            self._base(),
            params={"restype": "container"},
            headers=headers,
            timeout=self._request_timeout,
        )
        self._check(response, (200,))
        if response.headers.get("x-ms-blob-public-access"):
            raise OperationNotReadyError("runner artifact container must be private")

    async def put(self, object_name: str, content: bytes) -> None:
        if not self._policy.writes_enabled:
            raise OperationNotReadyError("Azure artifact writes are disabled")
        if len(content) > self._policy.max_artifact_bytes:
            raise OperationNotReadyError("artifact exceeds the configured size limit")
        await self.validate_container()
        headers = await self._headers()
        headers.update(
            {
                "x-ms-blob-type": "BlockBlob",
                "x-ms-meta-orvion-organization": str(self._binding.organization_id),
            }
        )
        response = await self._client.put(
            self._object_url(object_name),
            content=content,
            headers=headers,
            timeout=self._request_timeout,
        )
        self._check(response, (201,))

    async def get(self, object_name: str) -> bytes:
        response = await self._client.get(
            self._object_url(object_name),
            headers=await self._headers(),
            timeout=self._request_timeout,
        )
        self._check(response, (200,))
        if len(response.content) > self._policy.max_artifact_bytes:
            raise UpstreamUnavailableError("stored artifact exceeds the policy limit")
        return response.content

    async def exists(self, object_name: str) -> bool:
        response = await self._client.head(
            self._object_url(object_name),
            headers=await self._headers(),
            timeout=self._request_timeout,
        )
        if response.status_code == 404:
            return False
        self._check(response, (200,))
        return True
