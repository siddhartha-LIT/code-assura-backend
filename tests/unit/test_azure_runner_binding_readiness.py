from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from app.api.v1.azure import configure_runner_binding, get_runner_readiness
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.exceptions import EntityNotFoundError, OperationNotReadyError
from app.crud.memory_azure import (
    InMemoryAzureConnectionStore,
    InMemoryAzureRunnerBindingStore,
)
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnection,
    AzureConnectionStatus,
    AzureReadinessStatus,
    AzureRunnerBinding,
)
from app.schemas.azure import AzureRunnerBindingWrite
from app.services.azure_connection_service import AzureConnectionService
from app.services.azure_runner_binding_service import (
    _ARTIFACT_DATA_ACTIONS,
    _CONTROL_ACTIONS,
    AzureRunnerBindingService,
)
from app.services.integrations.azure_provider import (
    AzureRestDiscovery,
    AzureRunnerInspection,
)

SUBSCRIPTION = "00000000-0000-0000-0000-000000000111"
RESOURCE_GROUP = "rg-orvion-runner-nonprod"
PREFIX = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{RESOURCE_GROUP}/providers"
ENVIRONMENT_ID = f"{PREFIX}/Microsoft.App/managedEnvironments/orvion-runner-env"
JOB_ID = f"{PREFIX}/Microsoft.App/jobs/orvion-runner-job"
REGISTRY_ID = f"{PREFIX}/Microsoft.ContainerRegistry/registries/orvionrunneracr"
TASK_ID = f"{REGISTRY_ID}/tasks/orvion-runner-build"
STORAGE_ID = f"{PREFIX}/Microsoft.Storage/storageAccounts/orvionrunnerartifacts"
BLOB_ID = f"{STORAGE_ID}/blobServices/default/containers/runner-artifacts"
CONTROL_ID = (
    f"{PREFIX}/Microsoft.ManagedIdentity/userAssignedIdentities/"
    "orvion-runner-control"
)
WORKLOAD_ID = (
    f"{PREFIX}/Microsoft.ManagedIdentity/userAssignedIdentities/"
    "orvion-runner-workload"
)
IMAGE = "orvionrunneracr.azurecr.io/runner@sha256:" + "a" * 64


class UnusedProvider:
    pass


class Inspector:
    def __init__(self, inspection: AzureRunnerInspection) -> None:
        self.inspection = inspection

    def inspect_runner(self, _connection, _binding):
        return self.inspection


def values(connection_id):
    resources = (
        ENVIRONMENT_ID,
        JOB_ID,
        REGISTRY_ID,
        TASK_ID,
        BLOB_ID,
        CONTROL_ID,
        WORKLOAD_ID,
    )
    return {
        "connection_id": connection_id,
        "subscription_id": SUBSCRIPTION,
        "resource_group_name": RESOURCE_GROUP,
        "container_apps_environment_resource_id": ENVIRONMENT_ID,
        "container_apps_job_resource_id": JOB_ID,
        "acr_registry_resource_id": REGISTRY_ID,
        "acr_task_resource_id": TASK_ID,
        "blob_container_resource_id": BLOB_ID,
        "control_plane_identity_resource_id": CONTROL_ID,
        "workload_identity_resource_id": WORKLOAD_ID,
        "runner_image": IMAGE,
        "cpu_millis": 1000,
        "memory_mib": 2048,
        "timeout_seconds": 900,
        "allowed_resource_ids": list(resources),
    }


def good_inspection(*, rbac: bool = True) -> AzureRunnerInspection:
    resources = {
        ENVIRONMENT_ID.casefold(): {
            "properties": {
                "vnetConfiguration": {"infrastructureSubnetId": "/vnet/subnet"},
                "appLogsConfiguration": {"destination": "log-analytics"},
            }
        },
        JOB_ID.casefold(): {
            "properties": {
                "environmentId": ENVIRONMENT_ID,
                "identity": {
                    "userAssignedIdentities": {WORKLOAD_ID: {}},
                },
                "configuration": {
                    "triggerType": "Manual",
                    "replicaTimeout": 900,
                },
                "template": {
                    "containers": [
                        {
                            "image": IMAGE,
                            "resources": {"cpu": 1, "memory": "2Gi"},
                        }
                    ]
                },
            }
        },
        REGISTRY_ID.casefold(): {
            "properties": {
                "provisioningState": "Succeeded",
                "publicNetworkAccess": "Disabled",
            }
        },
        TASK_ID.casefold(): {"properties": {"status": "Enabled"}},
        BLOB_ID.casefold(): {"properties": {"publicAccess": "None"}},
        STORAGE_ID.casefold(): {
            "properties": {
                "publicNetworkAccess": "Disabled",
                "allowSharedKeyAccess": False,
                "networkAcls": {"defaultAction": "Deny"},
            }
        },
        CONTROL_ID.casefold(): {
            "properties": {"clientId": "control-client", "principalId": "control"}
        },
        WORKLOAD_ID.casefold(): {
            "properties": {"clientId": "workload-client", "principalId": "workload"}
        },
    }
    return AzureRunnerInspection(
        resources,
        _CONTROL_ACTIONS if rbac else frozenset(),
        _ARTIFACT_DATA_ACTIONS if rbac else frozenset(),
    )


def build_service(
    *,
    status=AzureConnectionStatus.CONNECTED,
    method=AzureAuthenticationMethod.WORKLOAD_IDENTITY,
    rbac=True,
):
    organization_id = uuid4()
    connection = AzureConnection(
        organization_id=organization_id,
        name="runner-control",
        tenant_id=str(uuid4()),
        client_id="control-client",
        authentication_method=method,
        default_subscription_id=SUBSCRIPTION,
        status=status,
    )
    connections = InMemoryAzureConnectionStore()
    connections.add(connection)
    connection_service = AzureConnectionService(connections, UnusedProvider())
    bindings = InMemoryAzureRunnerBindingStore()
    service = AzureRunnerBindingService(
        bindings,
        connection_service,
        Inspector(good_inspection(rbac=rbac)),
        execution_enabled=False,
    )
    return service, bindings, organization_id, connection


def test_binding_is_tenant_owned_audited_and_execution_stays_disabled() -> None:
    service, store, organization_id, connection = build_service()
    actor = uuid4()
    binding = service.configure(
        organization_id=organization_id,
        actor_user_id=actor,
        **values(connection.id),
    )
    service.configure(
        organization_id=organization_id,
        actor_user_id=actor,
        **values(connection.id),
    )
    assert binding.execution_enabled is False
    assert [item["action"] for item in store.audit_events] == [
        "azure.runner_binding.create",
        "azure.runner_binding.update",
    ]
    readiness = service.readiness(organization_id)
    checks = {item.name: item for item in readiness.checks}
    assert (
        checks["execution_disabled"].status
        is AzureReadinessStatus.READ_ONLY_VERIFIED
    )
    assert readiness.status is AzureReadinessStatus.NOT_VERIFIED


def test_cross_tenant_connection_and_invalid_connection_fail_closed() -> None:
    service, _store, organization_id, connection = build_service()
    with pytest.raises(EntityNotFoundError):
        service.configure(
            organization_id=uuid4(),
            actor_user_id=uuid4(),
            **values(connection.id),
        )
    invalid, _store, invalid_org, invalid_connection = build_service(
        status=AzureConnectionStatus.UNVALIDATED
    )
    with pytest.raises(OperationNotReadyError, match="not validated"):
        invalid.configure(
            organization_id=invalid_org,
            actor_user_id=uuid4(),
            **values(invalid_connection.id),
        )


def test_subscription_cli_and_resource_id_mismatches_are_rejected() -> None:
    service, _store, organization_id, connection = build_service()
    wrong = values(connection.id)
    wrong["subscription_id"] = str(uuid4())
    with pytest.raises(OperationNotReadyError, match="subscription"):
        service.configure(
            organization_id=organization_id,
            actor_user_id=uuid4(),
            **wrong,
        )
    cli, _store, cli_org, cli_connection = build_service(
        method=AzureAuthenticationMethod.AZURE_CLI
    )
    with pytest.raises(OperationNotReadyError, match="CLI"):
        cli.configure(
            organization_id=cli_org,
            actor_user_id=uuid4(),
            **values(cli_connection.id),
        )


@pytest.mark.parametrize(
    "missing",
    [JOB_ID, TASK_ID, BLOB_ID],
    ids=["unapproved-job", "unapproved-task", "unapproved-blob"],
)
def test_exact_resource_allowlist_rejects_unapproved_targets(missing: str) -> None:
    service, _store, organization_id, connection = build_service()
    payload = values(connection.id)
    payload["allowed_resource_ids"].remove(missing)
    payload["allowed_resource_ids"].append(f"{CONTROL_ID}-other")
    with pytest.raises(OperationNotReadyError, match="allowlist"):
        service.configure(
            organization_id=organization_id,
            actor_user_id=uuid4(),
            **payload,
        )


def test_missing_rbac_blocks_readiness_without_enabling_execution() -> None:
    service, _store, organization_id, connection = build_service(rbac=False)
    service.configure(
        organization_id=organization_id,
        actor_user_id=uuid4(),
        **values(connection.id),
    )
    readiness = service.readiness(organization_id)
    checks = {item.name: item for item in readiness.checks}
    assert readiness.status is AzureReadinessStatus.BLOCKED
    assert checks["control_plane_rbac"].status is AzureReadinessStatus.BLOCKED
    assert checks["artifact_access"].status is AzureReadinessStatus.BLOCKED
    assert readiness.execution_enabled is False


def test_api_contract_does_not_accept_an_execution_enable_switch() -> None:
    service, _store, organization_id, connection = build_service()
    principal = AuthenticatedPrincipal(
        subject="runner-admin",
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
    )
    payload = AzureRunnerBindingWrite(**values(connection.id))
    response = configure_runner_binding(
        payload,
        principal,
        ApplicationContainer(azure_runner_bindings=service),
    )
    readiness = get_runner_readiness(
        principal,
        ApplicationContainer(azure_runner_bindings=service),
    )
    assert response.execution_enabled is False
    assert readiness.execution_enabled is False
    with pytest.raises(ValidationError):
        AzureRunnerBindingWrite(
            **values(connection.id),
            execution_enabled=True,
        )


class ReadOnlyDiscovery(AzureRestDiscovery):
    @contextmanager
    def _credential(self, _connection):
        yield object()

    def _access_token(self, _credential):
        return "read-only-token"


def test_live_readiness_inspector_issues_get_requests_only() -> None:
    methods = []
    role_prefix = (
        f"/subscriptions/{SUBSCRIPTION}/providers/"
        "Microsoft.Authorization/roleDefinitions"
    )
    control_role = f"{role_prefix}/control"
    data_role = f"{role_prefix}/data"

    def handler(request: httpx.Request):
        methods.append(request.method)
        path = request.url.path
        if path.endswith("/roleAssignments"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "properties": {
                                "principalId": "control",
                                "roleDefinitionId": control_role,
                            }
                        },
                        {
                            "properties": {
                                "principalId": "workload",
                                "roleDefinitionId": data_role,
                            }
                        },
                    ]
                },
            )
        if path.endswith("/roleDefinitions/control"):
            return httpx.Response(
                200,
                json={"properties": {"permissions": [{"actions": ["*"]}]}},
            )
        if path.endswith("/roleDefinitions/data"):
            return httpx.Response(
                200,
                json={
                    "properties": {
                        "permissions": [{"dataActions": list(_ARTIFACT_DATA_ACTIONS)}]
                    }
                },
            )
        if path.casefold() == CONTROL_ID.casefold():
            return httpx.Response(200, json={"properties": {"principalId": "control"}})
        if path.casefold() == WORKLOAD_ID.casefold():
            return httpx.Response(200, json={"properties": {"principalId": "workload"}})
        return httpx.Response(200, json={"properties": {}})

    connection = AzureConnection(
        organization_id=uuid4(),
        name="runner-control",
        tenant_id=str(uuid4()),
        client_id="control-client",
        authentication_method=AzureAuthenticationMethod.WORKLOAD_IDENTITY,
        default_subscription_id=SUBSCRIPTION,
        status=AzureConnectionStatus.CONNECTED,
    )
    payload = values(connection.id)
    binding = AzureRunnerBinding(
        organization_id=connection.organization_id,
        **payload,
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        inspection = ReadOnlyDiscovery(
            client,
            management_endpoint="https://management.azure.com",
            allow_local_cli=False,
            federated_token_file=None,
        ).inspect_runner(connection, binding)
    assert inspection.control_plane_actions == _CONTROL_ACTIONS
    assert methods and set(methods) == {"GET"}
