"""Tenant-scoped Azure Container Apps deployment adapter.

The adapter performs no discovery by name and never creates infrastructure. Every
operation is restricted to the resource IDs saved in a validated project CD
configuration. It is wired only when live project deployment execution is enabled.
"""

import asyncio
import copy
import time
from typing import Any, Protocol
from urllib.parse import urlparse
from uuid import UUID

import httpx

from app.core.exceptions import OperationNotReadyError
from app.domain.integrations.azure import AzureConnection

_CONTAINER_APPS_API = "2025-07-01"
_ACR_API = "2023-07-01"


class AzureDeploymentTransport(Protocol):
    def get_resource(
        self, connection: AzureConnection, resource_id: str, api_version: str
    ) -> dict[str, Any]: ...

    def list_resources(
        self, connection: AzureConnection, resource_id: str, api_version: str
    ) -> list[dict[str, Any]]: ...

    def write_resource(
        self,
        connection: AzureConnection,
        method: str,
        resource_id: str,
        api_version: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...

    def query_logs(
        self,
        connection: AzureConnection,
        workspace_id: str,
        query: str,
        timespan: str,
    ) -> dict[str, Any]: ...


class AzureExecutionLogError(OperationNotReadyError):
    def __init__(self, message: str, *, log_entries=(), log_reason=None) -> None:
        super().__init__(message)
        self.log_entries = tuple(log_entries)
        self.log_reason = log_reason


class AzureContainerAppsDeploymentAdapter:
    execution_mode = "REAL"

    def __init__(
        self,
        connections,
        transport: AzureDeploymentTransport,
        *,
        poll_interval_seconds: float,
        timeout_seconds: int,
        approved_write_resource_ids: tuple[str, ...] = (),
    ) -> None:
        self._connections = connections
        self._transport = transport
        self._poll_interval = poll_interval_seconds
        self._timeout = timeout_seconds
        self._approved_write_resource_ids = {
            item.casefold() for item in approved_write_resource_ids
        }

    def _require_approved_write_target(self, resource_id: str) -> None:
        if resource_id.casefold() not in self._approved_write_resource_ids:
            raise OperationNotReadyError(
                "Azure write target is not in the approved project deployment allowlist"
            )

    @staticmethod
    def _parts(resource_id: str) -> tuple[str, str, str, str]:
        parts = [part for part in resource_id.strip().split("/") if part]
        lowered = [part.casefold() for part in parts]
        try:
            subscription = parts[lowered.index("subscriptions") + 1]
            group = parts[lowered.index("resourcegroups") + 1]
            provider_index = lowered.index("providers")
            resource_type = "/".join(parts[provider_index + 1 : provider_index + 3])
            name = parts[provider_index + 3]
        except (ValueError, IndexError) as exc:
            raise OperationNotReadyError(
                "configured Azure resource ID is invalid"
            ) from exc
        return subscription, group, resource_type.casefold(), name

    @classmethod
    def _require_target(
        cls,
        resource_id: str,
        binding: dict[str, object],
        expected_type: str,
    ) -> None:
        subscription, group, resource_type, _ = cls._parts(resource_id)
        if subscription.casefold() != str(binding["subscription_id"]).casefold():
            raise OperationNotReadyError(
                "configured Azure resource is outside the selected subscription"
            )
        if group.casefold() != str(binding["resource_group"]).casefold():
            raise OperationNotReadyError(
                "configured Azure resource is outside the selected resource group"
            )
        if resource_type != expected_type.casefold():
            raise OperationNotReadyError(
                f"configured Azure resource is not a {expected_type} resource"
            )

    async def _connection(self, binding: dict[str, object]) -> AzureConnection:
        try:
            organization_id = UUID(str(binding["organization_id"]))
            connection_id = UUID(str(binding["azure_connection_id"]))
            subscription_id = str(binding["subscription_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise OperationNotReadyError(
                "deployment binding has no tenant-scoped Azure connection"
            ) from exc
        return await asyncio.to_thread(
            self._connections.authorize_resource_operation,
            organization_id,
            connection_id,
            subscription_id,
        )

    async def _get(
        self, connection: AzureConnection, resource_id: str, api_version: str
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._transport.get_resource, connection, resource_id, api_version
        )

    async def _list(
        self, connection: AzureConnection, resource_id: str, api_version: str
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            self._transport.list_resources, connection, resource_id, api_version
        )

    async def _write(
        self,
        connection: AzureConnection,
        method: str,
        resource_id: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._transport.write_resource,
            connection,
            method,
            resource_id,
            _CONTAINER_APPS_API,
            payload,
        )

    @staticmethod
    def _properties(resource: dict[str, Any]) -> dict[str, Any]:
        value = resource.get("properties")
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _kql(value: str) -> str:
        return value.replace("'", "''")

    @staticmethod
    def _parse_log_rows(payload: dict[str, Any]) -> tuple[dict[str, str], ...]:
        entries: list[dict[str, str]] = []
        remaining = 48_000
        for table in payload.get("tables", []):
            if not isinstance(table, dict):
                continue
            columns = [
                str(item.get("name") or "")
                for item in table.get("columns", [])
                if isinstance(item, dict)
            ]
            for row in table.get("rows", []):
                if not isinstance(row, list):
                    continue
                values = dict(zip(columns, row, strict=False))
                content = str(values.get("Log_s") or values.get("Message") or "")
                if not content or remaining <= 0:
                    continue
                encoded = content.encode("utf-8")[: min(8_000, remaining)]
                content = encoded.decode("utf-8", errors="ignore")
                remaining -= len(content.encode("utf-8"))
                stream_value = str(values.get("Stream_s") or "stdout").casefold()
                entries.append(
                    {
                        "stream": "stderr" if stream_value == "stderr" else "stdout",
                        "content": content,
                    }
                )
        return tuple(entries)

    async def _execution_logs(
        self,
        connection: AzureConnection,
        environment_id: str,
        *,
        execution_id: str | None = None,
        revision: str | None = None,
        deadline: float,
    ) -> tuple[tuple[dict[str, str], ...], str | None]:
        query_logs = getattr(self._transport, "query_logs", None)
        if not callable(query_logs):
            return (), "Azure transport has no Log Analytics integration"
        try:
            environment = await self._get(
                connection, environment_id, _CONTAINER_APPS_API
            )
            properties = self._properties(environment)
            app_logs = properties.get("appLogsConfiguration")
            app_logs = app_logs if isinstance(app_logs, dict) else {}
            analytics = app_logs.get("logAnalyticsConfiguration")
            analytics = analytics if isinstance(analytics, dict) else {}
            workspace_id = str(analytics.get("customerId") or "").strip()
            if not workspace_id:
                return (), "ACA environment has no configured Log Analytics workspace"
            if execution_id:
                execution_name = execution_id.rstrip("/").rsplit("/", 1)[-1]
                query = (
                    "ContainerAppConsoleLogs_CL\n"
                    f"| where ContainerGroupName_s == '{self._kql(execution_name)}' "
                    "or ContainerGroupName_s startswith "
                    f"'{self._kql(execution_name)}-'\n"
                    "| order by TimeGenerated asc\n"
                    "| extend Stream_s=column_ifexists('Stream_s', '')\n"
                    "| project TimeGenerated, Log_s, Stream_s, ContainerName_s"
                )
            else:
                query = (
                    "union isfuzzy=true ContainerAppConsoleLogs_CL, "
                    "ContainerAppSystemLogs_CL\n"
                    f"| where RevisionName_s == '{self._kql(revision or '')}'\n"
                    "| order by TimeGenerated asc\n"
                    "| extend Stream_s=column_ifexists('Stream_s', '')\n"
                    "| project TimeGenerated, Log_s, Stream_s, ContainerName_s"
                )
            last_error: str | None = None
            for attempt in range(3):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return (), "stage deadline elapsed before logs became available"
                try:
                    payload = await asyncio.wait_for(
                        asyncio.to_thread(
                            query_logs, connection, workspace_id, query, "PT30M"
                        ),
                        timeout=remaining,
                    )
                except TimeoutError:
                    return (), "Log Analytics query reached the existing stage deadline"
                except Exception as exc:
                    last_error = str(exc)
                    if getattr(exc, "access_denied", False):
                        return (), last_error
                    if attempt == 2:
                        return (), last_error
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return (), last_error
                    await asyncio.sleep(min(self._poll_interval, remaining))
                    continue
                entries = self._parse_log_rows(payload)
                if entries:
                    return entries, None
                remaining = deadline - time.monotonic()
                if attempt == 2 or remaining <= 0:
                    break
                await asyncio.sleep(min(self._poll_interval, remaining))
            return (
                (),
                last_error
                or "no matching console logs arrived within the bounded query window",
            )
        except Exception as exc:
            return (), str(exc)

    async def run_migration(
        self,
        binding: dict[str, object],
        migration: dict[str, object],
        deployment_id: UUID,
    ) -> dict[str, object]:
        del deployment_id
        job_id = str(migration.get("job_resource_id") or "")
        self._require_target(job_id, binding, "Microsoft.App/jobs")
        self._require_approved_write_target(job_id)
        connection = await self._connection(binding)
        job = await self._get(connection, job_id, _CONTAINER_APPS_API)
        environment_id = str(
            self._properties(job).get("environmentId")
            or self._properties(job).get("managedEnvironmentId")
            or ""
        )
        expected_environment = str(binding["managed_environment_resource_id"])
        if environment_id.casefold() != expected_environment.casefold():
            raise OperationNotReadyError(
                "migration job does not belong to the selected managed environment"
            )
        if migration.get("expected_revision"):
            raise OperationNotReadyError(
                "expected database revision verification requires an approved verifier "
                "job contract"
            )
        started = await self._write(connection, "POST", f"{job_id}/start", {})
        execution_id = str(started.get("id") or "")
        execution_name = str(started.get("name") or "")
        if not execution_id and execution_name:
            execution_id = f"{job_id}/executions/{execution_name}"
        if not execution_id:
            location = str(started.get("_operation_location") or "")
            parsed_path = urlparse(location).path if location else ""
            if parsed_path.casefold().startswith(job_id.casefold() + "/executions/"):
                execution_id = parsed_path
        if not execution_id:
            raise OperationNotReadyError(
                "Azure accepted the migration job but returned no execution ID"
            )

        deadline = time.monotonic() + self._timeout
        while time.monotonic() < deadline:
            execution = await self._get(connection, execution_id, _CONTAINER_APPS_API)
            status = str(self._properties(execution).get("status") or "").casefold()
            if status == "succeeded":
                log_entries, log_reason = await self._execution_logs(
                    connection,
                    expected_environment,
                    execution_id=execution_id,
                    deadline=deadline,
                )
                return {
                    "status": "SUCCEEDED",
                    "execution_id": execution_id,
                    "schema_revision_verified": False,
                    "events": ["Azure Container Apps migration job succeeded"],
                    "log_entries": log_entries,
                    "log_reason": log_reason,
                }
            if status in {"failed", "stopped", "cancelled", "canceled"}:
                log_entries, log_reason = await self._execution_logs(
                    connection,
                    expected_environment,
                    execution_id=execution_id,
                    deadline=deadline,
                )
                return {
                    "status": "FAILED",
                    "execution_id": execution_id,
                    "error": (
                        f"Azure migration job finished with status {status.upper()}"
                    ),
                    "schema_revision_verified": False,
                    "log_entries": log_entries,
                    "log_reason": log_reason,
                }
            await asyncio.sleep(self._poll_interval)
        raise OperationNotReadyError("Azure migration job verification timed out")

    async def _validate_app_target(
        self,
        binding: dict[str, object],
        connection: AzureConnection,
        app: dict[str, Any],
    ) -> tuple[dict[str, Any], str]:
        properties = self._properties(app)
        expected_environment = str(binding["managed_environment_resource_id"])
        actual_environment = str(
            properties.get("environmentId")
            or properties.get("managedEnvironmentId")
            or ""
        )
        if actual_environment.casefold() != expected_environment.casefold():
            raise OperationNotReadyError(
                "Container App does not belong to the selected managed environment"
            )

        required_identities = {
            str(item).casefold() for item in binding.get("identity_resource_ids", [])
        }
        special_identities = {"system", "system-environment"}
        identity = app.get("identity") if isinstance(app.get("identity"), dict) else {}
        assigned = {
            str(item).casefold()
            for item in (identity.get("userAssignedIdentities") or {})
        }
        if not (required_identities - special_identities).issubset(assigned):
            raise OperationNotReadyError(
                "Container App is missing a configured managed identity"
            )
        required_secrets = {
            str(item).rstrip("/").casefold()
            for item in binding.get("secret_references", [])
        }
        configuration = properties.get("configuration")
        configuration = configuration if isinstance(configuration, dict) else {}
        configured_secrets = {
            str(value).rstrip("/").casefold()
            for item in configuration.get("secrets", [])
            if isinstance(item, dict)
            for value in (item.get("name"), item.get("keyVaultUrl"))
            if value
        }
        if not required_secrets.issubset(configured_secrets):
            raise OperationNotReadyError(
                "Container App is missing a configured secret reference"
            )

        registry_id = str(binding["registry_resource_id"])
        self._require_target(
            registry_id, binding, "Microsoft.ContainerRegistry/registries"
        )
        registry = await self._get(connection, registry_id, _ACR_API)
        login_server = str(self._properties(registry).get("loginServer") or "")
        registries = configuration.get("registries", [])
        pull_binding = next(
            (
                item
                for item in registries
                if isinstance(item, dict)
                and str(item.get("server") or "").casefold() == login_server.casefold()
            ),
            None,
        )
        if not login_server or pull_binding is None:
            raise OperationNotReadyError(
                "Container App has no registry pull binding for the selected ACR"
            )
        pull_identity = str(pull_binding.get("identity") or "").casefold()
        if required_identities and pull_identity not in required_identities:
            raise OperationNotReadyError(
                "Container App registry pull identity does not match the "
                "configured identity"
            )
        system_assigned = "systemassigned" in str(identity.get("type") or "").casefold()
        if pull_identity == "system" and not system_assigned:
            raise OperationNotReadyError(
                "Container App registry pull identity is not assigned"
            )
        if pull_identity not in special_identities and pull_identity not in assigned:
            raise OperationNotReadyError(
                "Container App registry pull identity is not assigned"
            )
        return properties, login_server

    async def deploy_component(
        self,
        binding: dict[str, object],
        image_reference: str,
        deployment_id: UUID,
    ) -> dict[str, object]:
        if "@sha256:" not in image_reference:
            raise OperationNotReadyError("deployment image is not digest pinned")
        app_id = str(binding["container_app_resource_id"])
        self._require_target(app_id, binding, "Microsoft.App/containerApps")
        self._require_approved_write_target(app_id)
        connection = await self._connection(binding)
        app = await self._get(connection, app_id, _CONTAINER_APPS_API)
        properties, login_server = await self._validate_app_target(
            binding, connection, app
        )
        if not image_reference.casefold().startswith(login_server.casefold() + "/"):
            raise OperationNotReadyError(
                "deployment image does not belong to the selected ACR"
            )

        template = copy.deepcopy(properties.get("template") or {})
        containers = template.get("containers")
        if not isinstance(containers, list) or not containers:
            raise OperationNotReadyError("Container App has no deployable container")
        configured_name = str(binding.get("container_name") or "").strip()
        if configured_name:
            selected = next(
                (
                    item
                    for item in containers
                    if isinstance(item, dict)
                    and str(item.get("name") or "") == configured_name
                ),
                None,
            )
        elif len(containers) == 1 and isinstance(containers[0], dict):
            selected = containers[0]
        else:
            selected = None
        if selected is None:
            raise OperationNotReadyError(
                "Container App container name is required for a multi-container target"
            )

        previous_image = str(selected.get("image") or "")
        previous_revision = str(properties.get("latestReadyRevisionName") or "")
        selected["image"] = image_reference
        runtime = (
            binding.get("runtime") if isinstance(binding.get("runtime"), dict) else {}
        )
        selected["resources"] = {
            **(selected.get("resources") or {}),
            "cpu": runtime.get("cpu", 0.5),
            "memory": runtime.get("memory", "1Gi"),
        }
        health_path = str(runtime.get("health_path") or "").strip()
        target_port = runtime.get("target_port")
        if target_port and not selected.get("probes"):
            probe_target = (
                {"httpGet": {"path": health_path, "port": target_port}}
                if health_path
                else {"tcpSocket": {"port": target_port}}
            )
            selected["probes"] = [
                {
                    "type": "Startup",
                    **probe_target,
                    "periodSeconds": 5,
                    "failureThreshold": 30,
                },
                {
                    "type": "Readiness",
                    **probe_target,
                    "periodSeconds": 10,
                    "failureThreshold": 3,
                },
                {
                    "type": "Liveness",
                    **probe_target,
                    "initialDelaySeconds": 15,
                    "periodSeconds": 10,
                    "failureThreshold": 3,
                },
            ]
        scale = template.setdefault("scale", {})
        scale["minReplicas"] = runtime.get("min_replicas", 1)
        scale["maxReplicas"] = runtime.get("max_replicas", 3)
        component_token = str(binding["component_id"]).replace("-", "")[:8]
        operation = "rb" if binding.get("_revision_operation") == "rollback" else "orv"
        suffix = f"{operation}-{deployment_id.hex[:8]}-{component_token}"
        template["revisionSuffix"] = suffix

        configuration = copy.deepcopy(properties.get("configuration") or {})
        strategy = str(binding.get("strategy") or "single_revision")
        configuration["activeRevisionsMode"] = (
            "Single" if strategy == "single_revision" else "Multiple"
        )
        ingress_mode = str(runtime.get("ingress") or "none")
        if ingress_mode != "none":
            configuration["ingress"] = {
                "external": ingress_mode == "external",
                "targetPort": runtime.get("target_port"),
                "transport": "auto",
            }
        await self._write(
            connection,
            "PATCH",
            app_id,
            {"properties": {"template": template, "configuration": configuration}},
        )
        expected_revision = f"{self._parts(app_id)[3]}--{suffix}"
        binding["_expected_image_reference"] = image_reference
        binding["_expected_revision"] = expected_revision
        return {
            "revision": expected_revision,
            "previous_revision": previous_revision,
            "previous_image_reference": previous_image,
            "events": ["Azure accepted the digest-pinned Container App update"],
        }

    async def apply_strategy(
        self,
        binding: dict[str, object],
        revision: str,
        previous_revision: str,
    ) -> dict[str, object]:
        """Apply and verify revision traffic after the new revision is healthy."""
        strategy = str(binding.get("strategy") or "single_revision")
        if strategy == "single_revision":
            return {"traffic": {revision: 100}, "events": []}
        if strategy not in {"blue_green", "canary", "ab"}:
            raise OperationNotReadyError(
                "unsupported Container Apps deployment strategy"
            )
        if not previous_revision or previous_revision == revision:
            raise OperationNotReadyError(
                f"{strategy} requires an existing healthy revision"
            )

        app_id = str(binding["container_app_resource_id"])
        self._require_target(app_id, binding, "Microsoft.App/containerApps")
        self._require_approved_write_target(app_id)
        connection = await self._connection(binding)
        app = await self._get(connection, app_id, _CONTAINER_APPS_API)
        properties = self._properties(app)
        configuration = copy.deepcopy(properties.get("configuration") or {})
        ingress = copy.deepcopy(configuration.get("ingress") or {})
        if not ingress:
            raise OperationNotReadyError(
                f"{strategy} requires Container Apps ingress"
            )
        new_weight = (
            int(binding["_traffic_percentage_override"])
            if "_traffic_percentage_override" in binding
            else 0
            if strategy == "blue_green"
            else int(
                binding.get("traffic_percentage")
                or (10 if strategy == "canary" else 50)
            )
        )
        traffic = [
            {"revisionName": revision, "weight": new_weight},
            {"revisionName": previous_revision, "weight": 100 - new_weight},
        ]
        traffic = [item for item in traffic if item["weight"] > 0]
        ingress["traffic"] = traffic
        configuration["activeRevisionsMode"] = "Multiple"
        configuration["ingress"] = ingress
        await self._write(
            connection,
            "PATCH",
            app_id,
            {"properties": {"configuration": configuration}},
        )
        expected = {
            name: weight
            for name, weight in (
                (revision, new_weight),
                (previous_revision, 100 - new_weight),
            )
            if weight > 0
        }
        deadline = time.monotonic() + self._timeout
        while True:
            updated = await self._get(connection, app_id, _CONTAINER_APPS_API)
            actual = (
                self._properties(updated)
                .get("configuration", {})
                .get("ingress", {})
                .get("traffic", [])
            )
            actual_weights = {
                str(item.get("revisionName")): int(item.get("weight") or 0)
                for item in actual
                if isinstance(item, dict)
            }
            if all(
                actual_weights.get(name) == weight
                for name, weight in expected.items()
            ):
                break
            if time.monotonic() >= deadline:
                raise OperationNotReadyError(
                    "Azure Container Apps traffic verification timed out"
                )
            await asyncio.sleep(self._poll_interval)
        return {
            "traffic": {revision: new_weight, previous_revision: 100 - new_weight},
            "events": [f"{strategy} traffic applied and verified: new={new_weight}%"],
        }

    async def verify_component(
        self,
        binding: dict[str, object],
        revision: str,
        deployment_id: UUID,
    ) -> dict[str, object]:
        del deployment_id
        app_id = str(binding["container_app_resource_id"])
        self._require_target(app_id, binding, "Microsoft.App/containerApps")
        connection = await self._connection(binding)
        expected_image = str(binding.get("_expected_image_reference") or "")
        deadline = time.monotonic() + self._timeout
        while time.monotonic() < deadline:
            revisions = await self._list(
                connection, f"{app_id}/revisions", _CONTAINER_APPS_API
            )
            selected = next(
                (item for item in revisions if str(item.get("name")) == revision), None
            )
            if selected is None:
                await asyncio.sleep(self._poll_interval)
                continue
            properties = self._properties(selected)
            provisioning = str(properties.get("provisioningState") or "").casefold()
            health = str(properties.get("healthState") or "").casefold()
            if provisioning in {"failed", "degraded"} or health in {
                "unhealthy",
                "failed",
            }:
                log_entries, log_reason = await self._execution_logs(
                    connection,
                    str(binding["managed_environment_resource_id"]),
                    revision=revision,
                    deadline=deadline,
                )
                raise AzureExecutionLogError(
                    str(
                        properties.get("provisioningError")
                        or "ACA revision is unhealthy"
                    ),
                    log_entries=log_entries,
                    log_reason=log_reason,
                )
            containers = (
                properties.get("template", {}).get("containers", [])
                if isinstance(properties.get("template"), dict)
                else []
            )
            images = {
                str(item.get("image") or "")
                for item in containers
                if isinstance(item, dict)
            }
            if health == "healthy" and provisioning in {"provisioned", "succeeded"}:
                if expected_image not in images:
                    raise OperationNotReadyError(
                        "Azure revision image does not match the approved digest"
                    )
                try:
                    await self._verify_smoke_checks(binding, properties)
                except OperationNotReadyError as exc:
                    log_entries, log_reason = await self._execution_logs(
                        connection,
                        str(binding["managed_environment_resource_id"]),
                        revision=revision,
                        deadline=deadline,
                    )
                    raise AzureExecutionLogError(
                        str(exc),
                        log_entries=log_entries,
                        log_reason=log_reason,
                    ) from exc
                return {
                    "health": "HEALTHY",
                    "provisioning_state": provisioning.upper(),
                    "running_state": str(properties.get("runningState") or ""),
                    "fqdn": str(properties.get("fqdn") or ""),
                    "events": ["Azure revision and immutable image digest verified"],
                }
            await asyncio.sleep(self._poll_interval)
        log_entries, log_reason = await self._execution_logs(
            connection,
            str(binding["managed_environment_resource_id"]),
            revision=revision,
            deadline=deadline,
        )
        raise AzureExecutionLogError(
            "Azure Container App revision verification timed out",
            log_entries=log_entries,
            log_reason=log_reason,
        )

    async def _verify_smoke_checks(
        self, binding: dict[str, object], revision_properties: dict[str, Any]
    ) -> None:
        checks = [str(item).strip() for item in binding.get("smoke_checks", [])]
        if not checks:
            return
        fqdn = str(revision_properties.get("fqdn") or "").strip().casefold()
        if not fqdn:
            raise OperationNotReadyError("Azure revision has no FQDN for smoke checks")
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            for check in checks:
                url = f"https://{fqdn}{check}" if check.startswith("/") else check
                parsed = urlparse(url)
                if (
                    parsed.scheme != "https"
                    or (parsed.hostname or "").casefold() != fqdn
                ):
                    raise OperationNotReadyError(
                        "smoke check must target the verified Azure revision FQDN"
                    )
                response = await client.get(url)
                if response.status_code >= 400:
                    raise OperationNotReadyError(
                        f"smoke check failed with HTTP {response.status_code}"
                    )
