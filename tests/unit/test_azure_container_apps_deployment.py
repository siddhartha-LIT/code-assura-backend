import asyncio
from uuid import uuid4

import pytest

from app.core.exceptions import OperationNotReadyError
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnection,
    AzureConnectionStatus,
)
from app.services.azure_container_apps_deployment import (
    AzureContainerAppsDeploymentAdapter,
)

SUBSCRIPTION = "11111111-1111-1111-1111-111111111111"
GROUP = "rg-test"
ENVIRONMENT = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{GROUP}/providers/"
    "Microsoft.App/managedEnvironments/dev"
)
APP = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{GROUP}/providers/"
    "Microsoft.App/containerApps/api-dev"
)
JOB = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{GROUP}/providers/"
    "Microsoft.App/jobs/api-migrate-dev"
)
ACR = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{GROUP}/providers/"
    "Microsoft.ContainerRegistry/registries/testregistry"
)
IDENTITY = (
    f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{GROUP}/providers/"
    "Microsoft.ManagedIdentity/userAssignedIdentities/api-dev"
)


class Connections:
    def __init__(self, organization_id, connection):
        self.organization_id = organization_id
        self.connection = connection

    def authorize_resource_operation(
        self, organization_id, connection_id, subscription
    ):
        assert organization_id == self.organization_id
        assert connection_id == self.connection.id
        assert subscription == SUBSCRIPTION
        return self.connection


class Transport:
    def __init__(
        self,
        *,
        environment=ENVIRONMENT,
        pull_identity=IDENTITY,
        secrets=None,
        job_status="Succeeded",
        log_rows=None,
        log_error=None,
        log_errors=None,
        revision_health="Healthy",
    ):
        self.environment = environment
        self.pull_identity = pull_identity
        self.secrets = secrets or []
        self.writes = []
        self.image = "testregistry.azurecr.io/team/api@sha256:" + "a" * 64
        self.revision = "api-dev--old"
        self.job_status = job_status
        self.log_rows = log_rows if log_rows is not None else []
        self.log_error = log_error
        self.log_errors = list(log_errors or [])
        self.log_queries = []
        self.revision_health = revision_health
        self.configuration = {
            "activeRevisionsMode": "Single",
            "ingress": {"external": False, "targetPort": 8000, "transport": "auto"},
        }

    def get_resource(self, connection, resource_id, api_version):
        del connection, api_version
        if resource_id == APP:
            return {
                "identity": {
                    "type": "UserAssigned",
                    "userAssignedIdentities": {IDENTITY: {}},
                },
                "properties": {
                    "environmentId": self.environment,
                    "latestReadyRevisionName": "api-dev--old",
                    "configuration": {
                        **self.configuration,
                        "secrets": self.secrets,
                        "registries": [
                            {
                                "server": "testregistry.azurecr.io",
                                "identity": self.pull_identity,
                            }
                        ],
                    },
                    "template": {
                        "containers": [
                            {
                                "name": "api",
                                "image": "testregistry.azurecr.io/team/api@sha256:"
                                + "0" * 64,
                            }
                        ]
                    },
                },
            }
        if resource_id == ACR:
            return {"properties": {"loginServer": "testregistry.azurecr.io"}}
        if resource_id == JOB:
            return {"properties": {"environmentId": ENVIRONMENT}}
        if resource_id == ENVIRONMENT:
            return {
                "properties": {
                    "appLogsConfiguration": {
                        "logAnalyticsConfiguration": {"customerId": "workspace-123"}
                    }
                }
            }
        if resource_id == f"{JOB}/executions/run-1":
            return {"properties": {"status": self.job_status}}
        raise AssertionError(resource_id)

    def list_resources(self, connection, resource_id, api_version):
        del connection, api_version
        assert resource_id == f"{APP}/revisions"
        return [
            {
                "name": self.revision,
                "properties": {
                    "healthState": self.revision_health,
                    "provisioningState": "Provisioned",
                    "runningState": "Running",
                    "fqdn": "api-dev--revision.example.azurecontainerapps.io",
                    "template": {"containers": [{"name": "api", "image": self.image}]},
                },
            }
        ]

    def write_resource(
        self, connection, method, resource_id, api_version, payload=None
    ):
        del connection, api_version
        self.writes.append((method, resource_id, payload))
        if resource_id == f"{JOB}/start":
            return {"id": f"{JOB}/executions/run-1", "name": "run-1"}
        properties = payload["properties"]
        if "configuration" in properties:
            self.configuration = properties["configuration"]
        if "template" in properties:
            container = properties["template"]["containers"][0]
            self.image = container["image"]
            suffix = properties["template"]["revisionSuffix"]
            self.revision = f"api-dev--{suffix}"
        return {}

    def query_logs(self, connection, workspace_id, query, timespan):
        del connection
        self.log_queries.append((workspace_id, query, timespan))
        if self.log_errors:
            raise RuntimeError(self.log_errors.pop(0))
        if self.log_error:
            raise PermissionError(self.log_error)
        return {
            "tables": [
                {
                    "columns": [
                        {"name": "Log_s"},
                        {"name": "Stream_s"},
                    ],
                    "rows": self.log_rows,
                }
            ]
        }


def scenario(**transport_options):
    organization_id = uuid4()
    connection = AzureConnection(
        id=uuid4(),
        organization_id=organization_id,
        name="test",
        tenant_id=str(uuid4()),
        authentication_method=AzureAuthenticationMethod.WORKLOAD_IDENTITY,
        client_id=str(uuid4()),
        status=AzureConnectionStatus.CONNECTED,
    )
    transport = Transport(**transport_options)
    adapter = AzureContainerAppsDeploymentAdapter(
        Connections(organization_id, connection),
        transport,
        poll_interval_seconds=0.001,
        timeout_seconds=30,
        approved_write_resource_ids=(APP, JOB),
    )
    component_id = uuid4()
    binding = {
        "organization_id": str(organization_id),
        "azure_connection_id": str(connection.id),
        "subscription_id": SUBSCRIPTION,
        "resource_group": GROUP,
        "component_id": str(component_id),
        "managed_environment_resource_id": ENVIRONMENT,
        "container_app_resource_id": APP,
        "registry_resource_id": ACR,
        "identity_resource_ids": [IDENTITY],
        "runtime": {
            "cpu": 0.5,
            "memory": "1Gi",
            "min_replicas": 1,
            "max_replicas": 3,
            "ingress": "internal",
            "target_port": 8000,
        },
        "smoke_checks": [],
    }
    return adapter, transport, binding


def test_digest_pinned_deployment_and_revision_are_verified():
    adapter, transport, binding = scenario()
    deployment_id = uuid4()
    image = "testregistry.azurecr.io/team/api@sha256:" + "b" * 64

    deployed = asyncio.run(adapter.deploy_component(binding, image, deployment_id))
    verified = asyncio.run(
        adapter.verify_component(binding, str(deployed["revision"]), deployment_id)
    )

    assert transport.writes[0][0:2] == ("PATCH", APP)
    assert verified["health"] == "HEALTHY"
    assert transport.image == image
    assert deployed["previous_revision"] == "api-dev--old"


@pytest.mark.parametrize(
    ("strategy", "percentage", "expected"),
    [("blue_green", None, 0), ("canary", 15, 15), ("ab", 40, 40)],
)
def test_revision_traffic_strategy_is_applied_and_verified(
    strategy, percentage, expected
):
    adapter, transport, binding = scenario()
    binding["strategy"] = strategy
    binding["traffic_percentage"] = percentage
    deployed = asyncio.run(
        adapter.deploy_component(
            binding,
            "testregistry.azurecr.io/team/api@sha256:" + "b" * 64,
            uuid4(),
        )
    )
    result = asyncio.run(
        adapter.apply_strategy(
            binding,
            str(deployed["revision"]),
            str(deployed["previous_revision"]),
        )
    )

    assert result["traffic"][str(deployed["revision"])] == expected
    assert result["traffic"][str(deployed["previous_revision"])] == 100 - expected
    assert transport.configuration["activeRevisionsMode"] == "Multiple"


def test_blank_http_health_path_configures_tcp_probes():
    adapter, transport, binding = scenario()
    binding["runtime"]["health_path"] = None
    binding["runtime"]["target_port"] = 9000

    asyncio.run(
        adapter.deploy_component(
            binding,
            "testregistry.azurecr.io/team/api@sha256:" + "b" * 64,
            uuid4(),
        )
    )

    payload = transport.writes[0][2]
    probes = payload["properties"]["template"]["containers"][0]["probes"]
    assert {probe["type"] for probe in probes} == {
        "Startup",
        "Readiness",
        "Liveness",
    }
    assert all(probe["tcpSocket"] == {"port": 9000} for probe in probes)


def test_key_vault_secret_reference_is_authorized_by_configured_url():
    secret_url = "https://vault.example.net/secrets/database-url"
    adapter, _transport, binding = scenario(
        secrets=[{"name": "database-url", "keyVaultUrl": secret_url}]
    )
    binding["secret_references"] = [secret_url]

    asyncio.run(
        adapter.deploy_component(
            binding,
            "testregistry.azurecr.io/team/api@sha256:" + "b" * 64,
            uuid4(),
        )
    )


def test_revision_with_different_digest_is_rejected():
    adapter, transport, binding = scenario()
    deployment_id = uuid4()
    image = "testregistry.azurecr.io/team/api@sha256:" + "b" * 64
    deployed = asyncio.run(adapter.deploy_component(binding, image, deployment_id))
    transport.image = "testregistry.azurecr.io/team/api@sha256:" + "c" * 64

    with pytest.raises(OperationNotReadyError, match="approved digest"):
        asyncio.run(
            adapter.verify_component(binding, str(deployed["revision"]), deployment_id)
        )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"subscription_id": str(uuid4())}, "outside the selected subscription"),
        ({"resource_group": "different"}, "outside the selected resource group"),
    ],
)
def test_cross_boundary_container_app_is_rejected(change, message):
    adapter, transport, binding = scenario()
    binding.update(change)

    with pytest.raises(OperationNotReadyError, match=message):
        asyncio.run(
            adapter.deploy_component(
                binding,
                "testregistry.azurecr.io/team/api@sha256:" + "b" * 64,
                uuid4(),
            )
        )

    assert transport.writes == []


def test_wrong_environment_and_unassigned_pull_identity_are_rejected():
    adapter, transport, binding = scenario(environment=ENVIRONMENT + "-other")
    with pytest.raises(OperationNotReadyError, match="managed environment"):
        asyncio.run(
            adapter.deploy_component(
                binding,
                "testregistry.azurecr.io/team/api@sha256:" + "b" * 64,
                uuid4(),
            )
        )
    assert transport.writes == []


def test_system_environment_registry_identity_is_supported():
    adapter, transport, binding = scenario(pull_identity="system-environment")
    binding["identity_resource_ids"] = ["system-environment"]

    deployed = asyncio.run(
        adapter.deploy_component(
            binding,
            "testregistry.azurecr.io/team/api@sha256:" + "b" * 64,
            uuid4(),
        )
    )

    assert deployed["revision"].startswith("api-dev--")
    assert transport.writes[0][0:2] == ("PATCH", APP)

    adapter, transport, binding = scenario(pull_identity=IDENTITY + "-other")
    with pytest.raises(OperationNotReadyError, match="pull identity"):
        asyncio.run(
            adapter.deploy_component(
                binding,
                "testregistry.azurecr.io/team/api@sha256:" + "b" * 64,
                uuid4(),
            )
        )
    assert transport.writes == []


def test_configured_migration_job_must_succeed_in_selected_environment():
    adapter, transport, binding = scenario(
        log_rows=[
            ["INFO  [alembic.runtime.migration] Running upgrade", "stdout"],
            ["migration complete", "stdout"],
        ]
    )
    result = asyncio.run(
        adapter.run_migration(
            binding,
            {"job_resource_id": JOB, "expected_revision": None},
            uuid4(),
        )
    )

    assert result["status"] == "SUCCEEDED"
    assert result["execution_id"] == f"{JOB}/executions/run-1"
    assert "Running upgrade" in result["log_entries"][0]["content"]
    assert "run-1" in transport.log_queries[0][1]
    assert transport.writes == [("POST", f"{JOB}/start", {})]


def test_failed_migration_returns_traceback_and_exact_log_permission_reason():
    adapter, _, binding = scenario(
        job_status="Failed",
        log_rows=[["Traceback: alembic upgrade failed", "stderr"]],
    )

    result = asyncio.run(
        adapter.run_migration(
            binding, {"job_resource_id": JOB, "expected_revision": None}, uuid4()
        )
    )

    assert result["status"] == "FAILED"
    assert result["execution_id"].endswith("/executions/run-1")
    assert result["log_entries"] == (
        {"stream": "stderr", "content": "Traceback: alembic upgrade failed"},
    )

    adapter, _, binding = scenario(log_error="workspace query forbidden")
    result = asyncio.run(
        adapter.run_migration(
            binding, {"job_resource_id": JOB, "expected_revision": None}, uuid4()
        )
    )
    assert result["log_entries"] == ()
    assert result["log_reason"] == "workspace query forbidden"


def test_empty_migration_logs_use_only_three_bounded_queries():
    adapter, transport, binding = scenario(log_rows=[])

    result = asyncio.run(
        adapter.run_migration(
            binding, {"job_resource_id": JOB, "expected_revision": None}, uuid4()
        )
    )

    assert len(transport.log_queries) == 3
    assert "bounded query window" in result["log_reason"]


def test_delayed_log_ingestion_retries_then_returns_output():
    adapter, transport, binding = scenario(
        log_errors=["table not ready"],
        log_rows=[["alembic retry output", "stdout"]],
    )

    result = asyncio.run(
        adapter.run_migration(
            binding, {"job_resource_id": JOB, "expected_revision": None}, uuid4()
        )
    )

    assert len(transport.log_queries) == 2
    assert result["log_entries"][0]["content"] == "alembic retry output"


def test_failed_revision_includes_console_and_startup_logs():
    adapter, transport, binding = scenario(
        revision_health="Unhealthy",
        log_rows=[["Container crashed during startup", "stderr"]],
    )
    deployment_id = uuid4()
    image = "testregistry.azurecr.io/team/api@sha256:" + "b" * 64
    deployed = asyncio.run(adapter.deploy_component(binding, image, deployment_id))

    with pytest.raises(OperationNotReadyError) as captured:
        asyncio.run(
            adapter.verify_component(binding, str(deployed["revision"]), deployment_id)
        )

    assert (
        captured.value.log_entries[0]["content"] == "Container crashed during startup"
    )
    assert "ContainerAppSystemLogs_CL" in transport.log_queries[0][1]


def test_expected_database_revision_requires_verifier_contract():
    adapter, transport, binding = scenario()

    with pytest.raises(OperationNotReadyError, match="verifier job contract"):
        asyncio.run(
            adapter.run_migration(
                binding,
                {"job_resource_id": JOB, "expected_revision": "2026_10_22"},
                uuid4(),
            )
        )

    assert transport.writes == []
