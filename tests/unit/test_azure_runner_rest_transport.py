from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.core.exceptions import OperationNotReadyError
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnectionStatus,
)
from app.domain.isolated_runner import IsolatedJobState
from app.services.runners.azure import AzureRunnerBinding
from app.services.runners.azure_blob import (
    AzureBlobArtifactTransport,
    AzureBlobPolicy,
)
from app.services.runners.azure_rest import (
    AzureRestRunnerTransport,
    AzureRunnerPolicy,
)

SUBSCRIPTION = "00000000-0000-0000-0000-000000000111"
JOB_ID = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/runner-rg/"
    "providers/Microsoft.App/jobs/orvion-runner"
)
ENVIRONMENT_ID = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/runner-rg/"
    "providers/Microsoft.App/managedEnvironments/orvion-runner-env"
)
REGISTRY_ID = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/runner-rg/"
    "providers/Microsoft.ContainerRegistry/registries/orvionacr"
)
TASK_ID = f"{REGISTRY_ID}/tasks/orvion-build"
WORKLOAD_IDENTITY_ID = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/runner-rg/providers/"
    "Microsoft.ManagedIdentity/userAssignedIdentities/orvion-runner-workload"
)
BLOB_ID = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/runner-rg/providers/"
    "Microsoft.Storage/storageAccounts/orvionartifacts/blobServices/default/"
    "containers/runner-artifacts"
)


class Connections:
    def __init__(self, organization_id, connection_id, method=None):
        self.connection = SimpleNamespace(
            organization_id=organization_id,
            id=connection_id,
            status=AzureConnectionStatus.CONNECTED,
            authentication_method=method or AzureAuthenticationMethod.WORKLOAD_IDENTITY,
            client_id="runner-client",
            default_subscription_id=SUBSCRIPTION,
        )

    def get(self, organization_id, connection_id):
        assert organization_id == self.connection.organization_id
        assert connection_id == self.connection.id
        return self.connection


class Credentials:
    @contextmanager
    def credential(self, _connection):
        yield SimpleNamespace(get_token=lambda _scope: SimpleNamespace(token="token"))


def binding(organization_id=None, connection_id=None):
    return AzureRunnerBinding(
        organization_id or uuid4(),
        connection_id or uuid4(),
        SUBSCRIPTION,
        container_apps_job_resource_id=JOB_ID,
        acr_registry_resource_id=REGISTRY_ID,
        workload_identity_client_id="runner-client",
        acr_task_name="orvion-build",
        acr_approved_repository_url="https://github.com/orvion/pilot",
        blob_account_url="https://orvionartifacts.blob.core.windows.net",
        blob_container_name="runner-artifacts",
        blob_container_resource_id=BLOB_ID,
        container_apps_environment_resource_id=ENVIRONMENT_ID,
        acr_task_resource_id=TASK_ID,
        workload_identity_resource_id=WORKLOAD_IDENTITY_ID,
        approved_resource_ids=frozenset(
            {
                JOB_ID,
                ENVIRONMENT_ID,
                REGISTRY_ID,
                TASK_ID,
                BLOB_ID,
                WORKLOAD_IDENTITY_ID,
            }
        ),
    )


def job_payload():
    return {
        "properties": {
            "provisioningState": "Succeeded",
            "environmentId": ENVIRONMENT_ID,
            "configuration": {"triggerType": "Manual"},
            "template": {
                "containers": [
                    {
                        "name": "runner",
                        "image": "orvionacr.azurecr.io/runner@sha256:" + "a" * 64,
                        "resources": {"cpu": 1, "memory": "2Gi"},
                        "env": [{"name": "SCOPED_SECRET", "secretRef": "runner-ref"}],
                    }
                ]
            },
        },
        "identity": {
            "type": "UserAssigned",
            "userAssignedIdentities": {WORKLOAD_IDENTITY_ID: {}},
        },
    }


def test_azure_transport_reads_but_write_gate_fails_closed() -> None:
    target = binding()

    def handler(request: httpx.Request):
        assert request.method == "GET"
        return httpx.Response(200, json=job_payload())

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            transport = AzureRestRunnerTransport(
                Connections(target.organization_id, target.connection_id),
                client,
                Credentials(),
                AzureRunnerPolicy(),
            )
            assert (await transport.read_job_configuration(target))["identity"]
            with pytest.raises(OperationNotReadyError, match="disabled"):
                await transport.submit_container_apps_job(target, {"run_id": "run"})

    import asyncio

    asyncio.run(scenario())


def test_aca_submit_status_cancel_and_secret_reference_preservation() -> None:
    target = binding()
    calls = []

    def handler(request: httpx.Request):
        calls.append(request)
        if request.method == "GET" and request.url.path == JOB_ID:
            return httpx.Response(200, json=job_payload())
        if request.url.path.endswith("/start"):
            body = __import__("json").loads(request.content)
            env = body["template"]["containers"][0]["env"]
            assert {item["name"] for item in env} == {
                "SCOPED_SECRET",
                "ORVION_JOB_REQUEST_B64",
            }
            assert "runner-ref" in request.content.decode()
            assert "token" not in request.content.decode()
            return httpx.Response(200, json={"id": f"{JOB_ID}/executions/execution-1"})
        if request.method == "GET" and "/executions/" in request.url.path:
            return httpx.Response(200, json={"properties": {"status": "Succeeded"}})
        if request.url.path.endswith("/stop"):
            return httpx.Response(200)
        raise AssertionError(str(request.url))

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            transport = AzureRestRunnerTransport(
                Connections(target.organization_id, target.connection_id),
                client,
                Credentials(),
                AzureRunnerPolicy(True, frozenset({JOB_ID})),
            )
            external = await transport.submit_container_apps_job(
                target, {"run_id": "run", "credential_references": ["scoped"]}
            )
            assert (
                await transport.status(target, external)
            ).state is IsolatedJobState.SUCCEEDED
            await transport.cancel(target, external)

    import asyncio

    asyncio.run(scenario())
    assert any(request.url.path.endswith("/start") for request in calls)


def test_acr_task_returns_only_verified_immutable_digest() -> None:
    target = binding()

    def handler(request: httpx.Request):
        if "/tasks/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "properties": {
                        "status": "Enabled",
                        "trigger": {
                            "sourceTriggers": [
                                {
                                    "sourceRepository": {
                                        "repositoryUrl": "https://github.com/orvion/pilot"
                                    }
                                }
                            ]
                        },
                    }
                },
            )
        if request.url.path.endswith("/scheduleRun"):
            return httpx.Response(200, json={"id": f"{REGISTRY_ID}/runs/build-1"})
        if request.method == "GET" and "/runs/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "properties": {
                        "status": "Succeeded",
                        "outputImages": [
                            {
                                "registry": "orvionacr.azurecr.io",
                                "repository": "pilot",
                                "digest": "sha256:" + "b" * 64,
                            }
                        ],
                    }
                },
            )
        raise AssertionError(str(request.url))

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            transport = AzureRestRunnerTransport(
                Connections(target.organization_id, target.connection_id),
                client,
                Credentials(),
                AzureRunnerPolicy(True, frozenset({REGISTRY_ID})),
            )
            external = await transport.submit_acr_task(
                target,
                {
                    "source_commit": "a" * 40,
                    "run_id": str(uuid4()),
                    "action_definition_sha256": "c" * 64,
                },
            )
            result = await transport.status(target, external)
            assert result.state is IsolatedJobState.SUCCEEDED
            assert result.artifacts[0].sha256 == "b" * 64

    import asyncio

    asyncio.run(scenario())


def test_blob_transport_is_private_scoped_bounded_and_write_guarded() -> None:
    target = binding()
    stored = {}

    def handler(request: httpx.Request):
        if request.url.params.get("restype") == "container":
            return httpx.Response(200)
        key = request.url.path
        if request.method == "PUT":
            stored[key] = request.content
            return httpx.Response(201)
        if request.method == "HEAD":
            return httpx.Response(200 if key in stored else 404)
        if request.method == "GET":
            return httpx.Response(200, content=stored[key])
        raise AssertionError(str(request.url))

    name = f"organizations/{target.organization_id}/runs/{uuid4()}/digest/report.json"

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            disabled = AzureBlobArtifactTransport(
                Connections(target.organization_id, target.connection_id),
                target,
                client,
                Credentials(),
                AzureBlobPolicy(),
            )
            await disabled.validate_container()
            with pytest.raises(OperationNotReadyError, match="disabled"):
                await disabled.put(name, b"report")
            enabled = AzureBlobArtifactTransport(
                Connections(target.organization_id, target.connection_id),
                target,
                client,
                Credentials(),
                AzureBlobPolicy(True, 10),
            )
            await enabled.put(name, b"report")
            assert await enabled.exists(name)
            assert await enabled.get(name) == b"report"
            with pytest.raises(OperationNotReadyError, match="cross-tenant"):
                await enabled.get("organizations/other/runs/x/report")

    import asyncio

    asyncio.run(scenario())
