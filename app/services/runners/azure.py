"""Fail-closed Azure isolated-runner adapters; no SDK/network calls live here."""

import asyncio
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.core.exceptions import (
    OperationNotReadyError,
    UnsupportedOperationError,
    UpstreamUnavailableError,
)
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnectionStatus,
)
from app.domain.isolated_runner import (
    IsolatedJobHandle,
    IsolatedJobRequest,
    IsolatedJobResult,
    IsolatedJobState,
    RunnerCapability,
)
from app.services.azure_connection_service import AzureConnectionService


@dataclass(frozen=True, slots=True)
class AzureRunnerBinding:
    organization_id: UUID
    connection_id: UUID
    subscription_id: str
    container_apps_job_resource_id: str | None = None
    acr_registry_resource_id: str | None = None
    workload_identity_client_id: str | None = None
    acr_task_name: str | None = None
    acr_approved_repository_url: str | None = None
    blob_account_url: str | None = None
    blob_container_name: str | None = None
    container_apps_environment_resource_id: str | None = None
    acr_task_resource_id: str | None = None
    blob_container_resource_id: str | None = None
    control_plane_identity_resource_id: str | None = None
    workload_identity_resource_id: str | None = None
    approved_resource_ids: frozenset[str] = frozenset()

    def require_approved(self, resource_id: str | None) -> None:
        approved = {
            item.rstrip("/").casefold() for item in self.approved_resource_ids
        }
        if (
            not resource_id
            or resource_id.rstrip("/").casefold() not in approved
        ):
            raise OperationNotReadyError(
                "Azure runner target is not approved by the organization binding"
            )


class AzureRunnerTransport(Protocol):
    async def submit_container_apps_job(
        self, binding: AzureRunnerBinding, payload: dict[str, object]
    ) -> str: ...
    async def submit_acr_task(
        self, binding: AzureRunnerBinding, payload: dict[str, object]
    ) -> str: ...
    async def status(
        self, binding: AzureRunnerBinding, external_id: str
    ) -> IsolatedJobResult: ...
    async def cancel(self, binding: AzureRunnerBinding, external_id: str) -> None: ...
    async def logs(
        self, binding: AzureRunnerBinding, external_id: str, cursor: str | None
    ) -> tuple[str, str | None]: ...
    async def cleanup(self, binding: AzureRunnerBinding, external_id: str) -> None: ...


class UnconfiguredAzureRunnerTransport:
    async def _blocked(self):
        raise OperationNotReadyError(
            "Azure runner transport and workload identity are not configured"
        )

    async def submit_container_apps_job(self, *_args, **_kwargs):
        return await self._blocked()

    async def submit_acr_task(self, *_args, **_kwargs):
        return await self._blocked()

    async def status(self, *_args, **_kwargs):
        return await self._blocked()

    async def cancel(self, *_args, **_kwargs):
        await self._blocked()

    async def logs(self, *_args, **_kwargs):
        return await self._blocked()

    async def cleanup(self, *_args, **_kwargs):
        await self._blocked()


class AzureIsolatedRunnerAdapter:
    capabilities = frozenset(
        {
            RunnerCapability.TEST,
            RunnerCapability.VALIDATE,
            RunnerCapability.SECURITY_SCAN,
        }
    )

    def __init__(
        self,
        connections: AzureConnectionService,
        binding: AzureRunnerBinding,
        transport: AzureRunnerTransport,
    ) -> None:
        self._connections = connections
        self._binding = binding
        self._transport = transport

    def _authorize(self, request: IsolatedJobRequest) -> None:
        if request.organization_id != self._binding.organization_id:
            raise OperationNotReadyError(
                "runner binding does not belong to this organization"
            )
        connection = self._connections.get(
            request.organization_id, self._binding.connection_id
        )
        if connection.status is not AzureConnectionStatus.CONNECTED:
            raise OperationNotReadyError("Azure runner connection is not validated")
        if connection.authentication_method is AzureAuthenticationMethod.AZURE_CLI:
            raise OperationNotReadyError(
                "local Azure CLI identity cannot execute isolated tenant jobs"
            )
        if not self._binding.workload_identity_client_id:
            raise OperationNotReadyError("runner workload identity is not configured")
        self._binding.require_approved(
            self._binding.container_apps_job_resource_id
        )
        if not request.capabilities <= self.capabilities:
            raise UnsupportedOperationError(
                "Azure Container Apps Jobs capability mismatch"
            )

    def supports(self, request: IsolatedJobRequest) -> bool:
        return (
            request.organization_id == self._binding.organization_id
            and request.capabilities <= self.capabilities
        )

    async def submit(self, request: IsolatedJobRequest) -> IsolatedJobHandle:
        self._authorize(request)
        if not self._binding.container_apps_job_resource_id:
            raise OperationNotReadyError("Azure Container Apps Job is not configured")
        payload: dict[str, object] = {
            "contract_version": request.contract_version,
            "organization_id": str(request.organization_id),
            "project_id": str(request.project_id),
            "pipeline_id": str(request.pipeline_id),
            "run_id": str(request.run_id),
            "configuration_version_id": str(request.configuration_version_id),
            "source_commit": request.source_commit,
            "action_id": request.action_id,
            "action_definition_sha256": request.action_definition_sha256,
            "capabilities": sorted(item.value for item in request.capabilities),
            "limits": {
                "cpu_millis": request.limits.cpu_millis,
                "memory_mib": request.limits.memory_mib,
                "timeout_seconds": request.limits.timeout_seconds,
            },
            "credential_references": list(request.scoped_credential_references),
            "lease_fence": request.lease_fence,
            "correlation_id": str(request.correlation_id),
            "idempotency_key": request.idempotency_key,
        }
        external_id = await self._transport.submit_container_apps_job(
            self._binding, payload
        )
        if not external_id.strip():
            raise UpstreamUnavailableError("Azure returned no execution identifier")
        return IsolatedJobHandle(
            "azure_container_apps_jobs",
            external_id,
            request.organization_id,
            request.run_id,
            request.lease_fence,
            request.idempotency_key,
        )

    async def status(self, handle: IsolatedJobHandle) -> IsolatedJobResult:
        self._handle(handle)
        return await self._transport.status(self._binding, handle.external_id)

    async def cancel(self, handle: IsolatedJobHandle) -> None:
        self._handle(handle)
        await self._transport.cancel(self._binding, handle.external_id)

    async def logs(
        self, handle: IsolatedJobHandle, cursor: str | None
    ) -> tuple[str, str | None]:
        self._handle(handle)
        return await self._transport.logs(self._binding, handle.external_id, cursor)

    async def cleanup(self, handle: IsolatedJobHandle) -> None:
        self._handle(handle)
        await self._transport.cleanup(self._binding, handle.external_id)

    def _handle(self, handle: IsolatedJobHandle) -> None:
        if handle.organization_id != self._binding.organization_id:
            raise OperationNotReadyError("cross-organization runner handle rejected")


class AzureAcrTasksAdapter(AzureIsolatedRunnerAdapter):
    capabilities = frozenset({RunnerCapability.IMAGE_BUILD})

    async def submit(self, request: IsolatedJobRequest) -> IsolatedJobHandle:
        self._authorize(request)
        if not self._binding.acr_registry_resource_id:
            raise OperationNotReadyError("Azure ACR Tasks registry is not configured")
        self._binding.require_approved(self._binding.acr_registry_resource_id)
        if self._binding.acr_task_resource_id:
            self._binding.require_approved(self._binding.acr_task_resource_id)
        external_id = await self._transport.submit_acr_task(
            self._binding,
            {
                "contract_version": request.contract_version,
                "source_commit": request.source_commit,
                "action_definition_sha256": request.action_definition_sha256,
                "lease_fence": request.lease_fence,
                "idempotency_key": request.idempotency_key,
                "run_id": str(request.run_id),
            },
        )
        if not external_id.strip():
            raise UpstreamUnavailableError("Azure returned no ACR Task run identifier")
        return IsolatedJobHandle(
            "azure_acr_tasks",
            external_id,
            request.organization_id,
            request.run_id,
            request.lease_fence,
            request.idempotency_key,
        )


class ProviderBackedRunner:
    """Bridge the durable worker to one explicit isolated provider."""

    def __init__(self, resolver, registry, poll_seconds: float = 2.0) -> None:
        self._resolver = resolver
        self._registry = registry
        self._poll_seconds = max(0.1, poll_seconds)

    def request_for(self, job):
        return self._resolver(job)

    async def execute(self, request: IsolatedJobRequest) -> None:
        provider = self._registry.select(request)
        handle = await provider.submit(request)
        try:
            while True:
                result = await provider.status(handle)
                if result.state is IsolatedJobState.SUCCEEDED:
                    return
                if result.state in {
                    IsolatedJobState.FAILED,
                    IsolatedJobState.CANCELLED,
                    IsolatedJobState.TIMED_OUT,
                }:
                    raise UpstreamUnavailableError(
                        f"isolated runner finished with {result.state.value}"
                    )
                await asyncio.sleep(self._poll_seconds)
        except asyncio.CancelledError:
            await provider.cancel(handle)
            raise
        finally:
            await provider.cleanup(handle)
