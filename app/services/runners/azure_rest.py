"""Real Azure REST transport for pre-provisioned isolated runner resources.

All write operations are disabled unless both the global execution gate and an
exact resource-ID allowlist authorize the target.  This module never creates,
updates, or deletes Azure resources.
"""

import asyncio
import base64
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from azure.core.credentials import TokenCredential
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import (
    CredentialUnavailableError,
    ManagedIdentityCredential,
    WorkloadIdentityCredential,
)

from app.core.exceptions import (
    OperationNotReadyError,
    UnsupportedOperationError,
    UpstreamUnavailableError,
)
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnection,
    AzureConnectionStatus,
)
from app.domain.isolated_runner import (
    ArtifactReference,
    IsolatedJobResult,
    IsolatedJobState,
)
from app.services.azure_connection_service import AzureConnectionService
from app.services.runners.azure import AzureRunnerBinding

ACA_API_VERSION = "2025-07-01"
ACR_TASKS_API_VERSION = "2019-04-01"
_DIGEST = re.compile(r"^sha256:([0-9a-f]{64})$")
_ARM_ID = re.compile(
    r"^/subscriptions/(?P<subscription>[^/]+)/resourceGroups/(?P<group>[^/]+)/"
    r"providers/(?P<provider>[^/]+)/(?P<kind>[^/]+)/(?P<name>[^/?#]+)$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class AzureRunnerPolicy:
    execution_enabled: bool = False
    approved_resource_ids: frozenset[str] = frozenset()
    max_request_bytes: int = 32_768

    def require_write(self, resource_id: str) -> None:
        if not self.execution_enabled:
            raise OperationNotReadyError("Azure runner execution is disabled")
        approved = {item.rstrip("/").casefold() for item in self.approved_resource_ids}
        if resource_id.rstrip("/").casefold() not in approved:
            raise OperationNotReadyError(
                "Azure runner target is not approved for execution"
            )


class AzureExecutionCredentialProvider:
    """Creates only workload/managed identities suitable for execution."""

    def __init__(self, federated_token_file: str | None) -> None:
        self._federated_token_file = federated_token_file

    @contextmanager
    def credential(self, connection: AzureConnection) -> Iterator[TokenCredential]:
        if connection.authentication_method is AzureAuthenticationMethod.AZURE_CLI:
            raise OperationNotReadyError(
                "local Azure CLI identity cannot execute isolated tenant jobs"
            )
        credential: TokenCredential
        if (
            connection.authentication_method
            is AzureAuthenticationMethod.WORKLOAD_IDENTITY
        ):
            if not self._federated_token_file:
                raise OperationNotReadyError(
                    "Azure workload identity token file is not configured"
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


class AzureRestRunnerTransport:
    """Azure Container Apps Jobs and ACR Tasks REST implementation."""

    def __init__(
        self,
        connections: AzureConnectionService,
        client: httpx.AsyncClient,
        credentials: AzureExecutionCredentialProvider,
        policy: AzureRunnerPolicy,
        *,
        management_endpoint: str = "https://management.azure.com",
        request_timeout_seconds: float = 30.0,
    ) -> None:
        self._connections = connections
        self._client = client
        self._credentials = credentials
        self._policy = policy
        self._endpoint = management_endpoint.rstrip("/")
        self._request_timeout = min(max(request_timeout_seconds, 1.0), 120.0)

    def _connection(self, binding: AzureRunnerBinding) -> AzureConnection:
        connection = self._connections.get(
            binding.organization_id, binding.connection_id
        )
        if connection.status is not AzureConnectionStatus.CONNECTED:
            raise OperationNotReadyError("Azure runner connection is not validated")
        if connection.authentication_method is AzureAuthenticationMethod.AZURE_CLI:
            raise OperationNotReadyError(
                "local Azure CLI identity cannot execute isolated tenant jobs"
            )
        if connection.client_id != binding.workload_identity_client_id:
            raise OperationNotReadyError(
                "runner identity does not match the organization Azure connection"
            )
        if (
            connection.default_subscription_id
            and connection.default_subscription_id.casefold()
            != binding.subscription_id.casefold()
        ):
            raise OperationNotReadyError(
                "runner subscription does not match the Azure connection"
            )
        return connection

    @staticmethod
    def _target(
        resource_id: str | None,
        binding: AzureRunnerBinding,
        provider: str,
        kind: str,
    ) -> str:
        if not resource_id:
            raise OperationNotReadyError("Azure runner target is not configured")
        normalized = resource_id.rstrip("/")
        match = _ARM_ID.fullmatch(normalized)
        if (
            match is None
            or match["subscription"].casefold() != binding.subscription_id.casefold()
            or match["provider"].casefold() != provider.casefold()
            or match["kind"].casefold() != kind.casefold()
        ):
            raise OperationNotReadyError("Azure runner target resource ID is invalid")
        return normalized

    @staticmethod
    def _organization_target(binding: AzureRunnerBinding, resource_id: str) -> None:
        binding.require_approved(resource_id)

    async def _token(self, connection: AzureConnection, scope: str) -> str:
        try:
            with self._credentials.credential(connection) as credential:
                access = await asyncio.to_thread(credential.get_token, scope)
        except (ClientAuthenticationError, CredentialUnavailableError) as exc:
            raise OperationNotReadyError(
                "Azure workload identity authentication failed"
            ) from exc
        return access.token

    @staticmethod
    def _safe_error(response: httpx.Response) -> UpstreamUnavailableError:
        code = "AZURE_API_ERROR"
        try:
            payload = response.json()
            raw = payload.get("error", {}).get("code")
            if isinstance(raw, str) and raw:
                code = raw[:100]
        except (TypeError, ValueError):
            pass
        return UpstreamUnavailableError(
            f"Azure request failed with HTTP {response.status_code} ({code})"
        )

    async def _arm(
        self,
        binding: AzureRunnerBinding,
        method: str,
        path: str,
        api_version: str,
        *,
        body: dict[str, object] | None = None,
        expected: tuple[int, ...] = (200,),
    ) -> httpx.Response:
        connection = self._connection(binding)
        token = await self._token(connection, f"{self._endpoint}/.default")
        try:
            response = await self._client.request(
                method,
                f"{self._endpoint}{path}",
                params={"api-version": api_version},
                headers={"Authorization": f"Bearer {token}"},
                json=body,
                timeout=self._request_timeout,
            )
        except httpx.HTTPError as exc:
            raise UpstreamUnavailableError(
                "Azure Resource Manager is unavailable"
            ) from exc
        if response.status_code not in expected:
            raise self._safe_error(response)
        return response

    async def _long_running_result(
        self,
        binding: AzureRunnerBinding,
        response: httpx.Response,
    ) -> dict[str, Any]:
        if response.status_code == 200:
            return self._json(response)
        location = response.headers.get("Location")
        endpoint = urlparse(self._endpoint)
        parsed = urlparse(location) if location else None
        if (
            parsed is None
            or parsed.scheme != endpoint.scheme
            or parsed.netloc.casefold() != endpoint.netloc.casefold()
        ):
            raise UpstreamUnavailableError(
                "Azure returned an invalid operation polling URL"
            )
        connection = self._connection(binding)
        for _ in range(60):
            try:
                retry_after = float(response.headers.get("Retry-After", "1"))
            except ValueError:
                retry_after = 1.0
            delay = min(max(retry_after, 0.1), 5.0)
            await asyncio.sleep(delay)
            token = await self._token(connection, f"{self._endpoint}/.default")
            try:
                response = await self._client.get(
                    location,
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=self._request_timeout,
                )
            except httpx.HTTPError as exc:
                raise UpstreamUnavailableError(
                    "Azure operation polling is unavailable"
                ) from exc
            if response.status_code == 200:
                return self._json(response)
            if response.status_code != 202:
                raise self._safe_error(response)
        raise UpstreamUnavailableError("Azure operation polling timed out")

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamUnavailableError(
                "Azure returned an invalid response"
            ) from exc
        if not isinstance(payload, dict):
            raise UpstreamUnavailableError("Azure returned an invalid response")
        return payload

    async def read_job_configuration(
        self, binding: AzureRunnerBinding
    ) -> dict[str, Any]:
        job_id = self._target(
            binding.container_apps_job_resource_id,
            binding,
            "Microsoft.App",
            "jobs",
        )
        return self._json(await self._arm(binding, "GET", job_id, ACA_API_VERSION))

    async def check_job_environment(self, binding: AzureRunnerBinding) -> None:
        job = await self.read_job_configuration(binding)
        properties = job.get("properties")
        identity = job.get("identity")
        if not isinstance(properties, dict):
            raise OperationNotReadyError("Azure Container Apps Job is invalid")
        if str(properties.get("provisioningState", "")).casefold() != "succeeded":
            raise OperationNotReadyError("Azure Container Apps Job is not ready")
        configuration = properties.get("configuration")
        environment_id = str(properties.get("environmentId", ""))
        binding.require_approved(binding.container_apps_environment_resource_id)
        user_assigned = (
            identity.get("userAssignedIdentities", {})
            if isinstance(identity, dict)
            else {}
        )
        if (
            environment_id.casefold()
            != str(binding.container_apps_environment_resource_id or "").casefold()
            or not isinstance(configuration, dict)
            or str(configuration.get("triggerType", "Manual")).casefold() != "manual"
            or not isinstance(identity, dict)
            or str(identity.get("type", "None")).casefold() == "none"
            or not binding.workload_identity_resource_id
            or binding.workload_identity_resource_id.casefold()
            not in {str(item).casefold() for item in user_assigned}
        ):
            raise OperationNotReadyError(
                "Azure runner Job requires an environment, manual trigger, and identity"
            )

    async def read_registry_task_metadata(
        self, binding: AzureRunnerBinding
    ) -> dict[str, Any]:
        registry_id = self._target(
            binding.acr_registry_resource_id,
            binding,
            "Microsoft.ContainerRegistry",
            "registries",
        )
        if not binding.acr_task_name or not re.fullmatch(
            r"[A-Za-z0-9_-]{5,50}", binding.acr_task_name
        ):
            raise OperationNotReadyError("approved ACR Task name is not configured")
        task_id = f"{registry_id}/tasks/{binding.acr_task_name}"
        if (
            not binding.acr_task_resource_id
            or binding.acr_task_resource_id.casefold() != task_id.casefold()
        ):
            raise OperationNotReadyError(
                "approved ACR Task does not match the organization binding"
            )
        binding.require_approved(task_id)
        return self._json(
            await self._arm(
                binding,
                "GET",
                task_id,
                ACR_TASKS_API_VERSION,
            )
        )

    @staticmethod
    def _runner_template(job: dict[str, Any], payload: dict[str, object]) -> dict:
        properties = job.get("properties")
        template = properties.get("template") if isinstance(properties, dict) else None
        containers = template.get("containers") if isinstance(template, dict) else None
        if not isinstance(containers, list) or len(containers) != 1:
            raise OperationNotReadyError(
                "approved runner Job must contain exactly one runner container"
            )
        source = containers[0]
        if (
            not isinstance(source, dict)
            or not source.get("name")
            or not source.get("image")
        ):
            raise OperationNotReadyError("approved runner container is invalid")
        encoded = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        ).decode()
        container = {
            key: source[key]
            for key in ("name", "image", "command", "args", "resources")
            if key in source
        }
        existing = source.get("env")
        existing = existing if isinstance(existing, list) else []
        environment = [
            item
            for item in existing
            if isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and item.get("name") != "ORVION_JOB_REQUEST_B64"
            and ("secretRef" in item or "value" not in item)
        ]
        environment.append({"name": "ORVION_JOB_REQUEST_B64", "value": encoded})
        container["env"] = environment
        return {"containers": [container]}

    async def submit_container_apps_job(
        self, binding: AzureRunnerBinding, payload: dict[str, object]
    ) -> str:
        job_id = self._target(
            binding.container_apps_job_resource_id,
            binding,
            "Microsoft.App",
            "jobs",
        )
        self._policy.require_write(job_id)
        self._organization_target(binding, job_id)
        encoded_size = len(json.dumps(payload, separators=(",", ":")).encode())
        if encoded_size > self._policy.max_request_bytes:
            raise OperationNotReadyError("isolated runner request exceeds policy limit")
        job = await self.read_job_configuration(binding)
        await self.check_job_environment(binding)
        response = await self._arm(
            binding,
            "POST",
            f"{job_id}/start",
            ACA_API_VERSION,
            body={"template": self._runner_template(job, payload)},
            expected=(200, 202),
        )
        execution = await self._long_running_result(binding, response)
        execution_id = execution.get("id")
        if not isinstance(execution_id, str) or not execution_id.casefold().startswith(
            f"{job_id}/executions/".casefold()
        ):
            raise UpstreamUnavailableError(
                "Azure returned an invalid Job execution identifier"
            )
        return f"aca:{execution_id}"

    async def submit_acr_task(
        self, binding: AzureRunnerBinding, payload: dict[str, object]
    ) -> str:
        registry_id = self._target(
            binding.acr_registry_resource_id,
            binding,
            "Microsoft.ContainerRegistry",
            "registries",
        )
        self._policy.require_write(registry_id)
        self._organization_target(binding, registry_id)
        task = await self.read_registry_task_metadata(binding)
        properties = task.get("properties")
        if (
            not isinstance(properties, dict)
            or str(properties.get("status", "Enabled")).casefold() != "enabled"
        ):
            raise OperationNotReadyError("approved ACR Task is not enabled")
        trigger = properties.get("trigger")
        source_triggers = (
            trigger.get("sourceTriggers") if isinstance(trigger, dict) else None
        )
        approved_repository = (binding.acr_approved_repository_url or "").rstrip("/")
        configured_repositories = {
            str(item.get("sourceRepository", {}).get("repositoryUrl", "")).rstrip("/")
            for item in source_triggers or []
            if isinstance(item, dict) and isinstance(item.get("sourceRepository"), dict)
        }
        if (
            not approved_repository
            or approved_repository not in configured_repositories
        ):
            raise OperationNotReadyError(
                "ACR Task source repository does not match the approved repository"
            )
        values = [
            {
                "name": "ORVION_SOURCE_COMMIT",
                "value": payload["source_commit"],
                "isSecret": False,
            },
            {"name": "ORVION_RUN_ID", "value": payload["run_id"], "isSecret": False},
            {
                "name": "ORVION_ACTION_SHA256",
                "value": payload["action_definition_sha256"],
                "isSecret": False,
            },
        ]
        response = await self._arm(
            binding,
            "POST",
            f"{registry_id}/scheduleRun",
            ACR_TASKS_API_VERSION,
            body={
                "type": "TaskRunRequest",
                "taskName": binding.acr_task_name,
                "values": values,
            },
            expected=(200, 202),
        )
        run = await self._long_running_result(binding, response)
        run_id = run.get("id")
        if not isinstance(run_id, str) or not run_id.casefold().startswith(
            f"{registry_id}/runs/".casefold()
        ):
            raise UpstreamUnavailableError(
                "Azure returned an invalid ACR run identifier"
            )
        return f"acr:{run_id}"

    @staticmethod
    def _external(binding: AzureRunnerBinding, external_id: str) -> tuple[str, str]:
        try:
            provider, resource_id = external_id.split(":", 1)
        except ValueError as exc:
            raise OperationNotReadyError(
                "Azure execution identifier is invalid"
            ) from exc
        base = (
            binding.container_apps_job_resource_id
            if provider == "aca"
            else binding.acr_registry_resource_id
            if provider == "acr"
            else None
        )
        if not base or not resource_id.casefold().startswith(
            f"{base.rstrip('/')}/".casefold()
        ):
            raise OperationNotReadyError(
                "Azure execution is outside the approved target"
            )
        suffix = resource_id[len(base.rstrip("/")) + 1 :]
        expected_prefix = "executions/" if provider == "aca" else "runs/"
        if not suffix.startswith(expected_prefix) or not re.fullmatch(
            r"[A-Za-z0-9_.()-]+", suffix[len(expected_prefix) :]
        ):
            raise OperationNotReadyError("Azure execution identifier is invalid")
        return provider, resource_id

    async def status(
        self, binding: AzureRunnerBinding, external_id: str
    ) -> IsolatedJobResult:
        provider, resource_id = self._external(binding, external_id)
        version = ACA_API_VERSION if provider == "aca" else ACR_TASKS_API_VERSION
        result = self._json(await self._arm(binding, "GET", resource_id, version))
        properties = result.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        raw = str(properties.get("status") or properties.get("runningState") or "")
        state = self._state(raw)
        exit_code = properties.get("exitCode")
        artifacts: tuple[ArtifactReference, ...] = ()
        if provider == "acr" and state is IsolatedJobState.SUCCEEDED:
            registry_id = self._target(
                binding.acr_registry_resource_id,
                binding,
                "Microsoft.ContainerRegistry",
                "registries",
            )
            artifacts = self._image_artifacts(
                properties, f"{registry_id.rsplit('/', 1)[-1]}.azurecr.io"
            )
            if not artifacts:
                return IsolatedJobResult(
                    IsolatedJobState.FAILED,
                    error_code="MISSING_IMMUTABLE_IMAGE_DIGEST",
                )
        return IsolatedJobResult(
            state,
            exit_code=exit_code if isinstance(exit_code, int) else None,
            artifacts=artifacts,
        )

    @staticmethod
    def _state(value: str) -> IsolatedJobState:
        normalized = value.casefold()
        if normalized in {"succeeded", "completed"}:
            return IsolatedJobState.SUCCEEDED
        if normalized in {"failed", "error"}:
            return IsolatedJobState.FAILED
        if normalized in {"canceled", "cancelled", "stopped"}:
            return IsolatedJobState.CANCELLED
        if normalized in {"timeout", "timedout", "timed_out"}:
            return IsolatedJobState.TIMED_OUT
        if normalized in {"", "pending", "queued", "started", "running", "processing"}:
            return IsolatedJobState.RUNNING
        raise UpstreamUnavailableError("Azure returned an unknown execution state")

    @staticmethod
    def _image_artifacts(
        properties: dict[str, Any], expected_registry: str
    ) -> tuple[ArtifactReference, ...]:
        images = properties.get("outputImages")
        artifacts: list[ArtifactReference] = []
        if not isinstance(images, list):
            return ()
        for image in images:
            if not isinstance(image, dict):
                continue
            digest = image.get("digest")
            match = _DIGEST.fullmatch(digest) if isinstance(digest, str) else None
            registry, repository = image.get("registry"), image.get("repository")
            if (
                match
                and isinstance(registry, str)
                and registry.casefold() == expected_registry.casefold()
                and isinstance(repository, str)
            ):
                artifacts.append(
                    ArtifactReference(
                        f"oci://{registry}/{repository}@{digest}", match.group(1)
                    )
                )
        return tuple(artifacts)

    async def cancel(self, binding: AzureRunnerBinding, external_id: str) -> None:
        provider, resource_id = self._external(binding, external_id)
        target = (
            binding.container_apps_job_resource_id
            if provider == "aca"
            else binding.acr_registry_resource_id
        )
        self._policy.require_write(str(target))
        self._organization_target(binding, str(target))
        await self._arm(
            binding,
            "POST",
            f"{resource_id}/stop" if provider == "aca" else f"{resource_id}/cancel",
            ACA_API_VERSION if provider == "aca" else ACR_TASKS_API_VERSION,
            expected=(200, 202),
        )

    async def logs(
        self, binding: AzureRunnerBinding, external_id: str, cursor: str | None
    ) -> tuple[str, str | None]:
        provider, resource_id = self._external(binding, external_id)
        if provider == "aca":
            raise UnsupportedOperationError(
                "Container Apps Job logs require the approved monitoring workspace"
            )
        response = self._json(
            await self._arm(
                binding,
                "POST",
                f"{resource_id}/listLogSasUrl",
                ACR_TASKS_API_VERSION,
            )
        )
        link = response.get("logLink")
        parsed = urlparse(link) if isinstance(link, str) else None
        if (
            parsed is None
            or parsed.scheme != "https"
            or not parsed.hostname
            or not parsed.hostname.casefold().endswith(".blob.core.windows.net")
        ):
            raise UpstreamUnavailableError("Azure returned an invalid ACR log link")
        try:
            downloaded = await self._client.get(link, timeout=self._request_timeout)
            downloaded.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamUnavailableError("ACR run logs are unavailable") from exc
        try:
            offset = int(cursor or "0")
        except ValueError as exc:
            raise OperationNotReadyError("log cursor is invalid") from exc
        if offset < 0:
            raise OperationNotReadyError("log cursor is invalid")
        content = downloaded.content[:1_048_576]
        chunk = content[offset:].decode("utf-8", errors="replace")
        return chunk, str(len(content))

    async def cleanup(self, binding: AzureRunnerBinding, external_id: str) -> None:
        self._external(binding, external_id)
        # Executions and archived ACR runs are retained by pre-approved Azure policy.
        # This transport deliberately performs no resource deletion.
