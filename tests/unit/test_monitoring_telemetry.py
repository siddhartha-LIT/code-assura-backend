import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx

from app.services.integrations.azure_provider import AzureRestDiscovery
from app.services.monitoring_telemetry import (
    AzureContainerAppsTelemetryProvider,
    LocalHealthTelemetryProvider,
)


def scope():
    return {
        "organization_id": uuid4(),
        "project_id": uuid4(),
        "environment": "dev",
        "component_id": uuid4(),
    }


def test_local_probe_requires_exact_scope_and_allowlisted_url():
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(200, json={"status": "ok"})

    values = scope()
    key = LocalHealthTelemetryProvider.scope_key(**values)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = LocalHealthTelemetryProvider(
        client,
        sources_json=json.dumps({key: "http://orvion-api:8000/ready"}),
        allowed_hosts=("orvion-api",),
        allow_http=True,
        timeout_seconds=1,
        freshness_seconds=30,
    )
    result = asyncio.run(provider.observe(**values))
    assert result.current_health == "HEALTHY"
    assert result.availability.source == "local_health_probe"
    assert result.availability.fresh_until > result.availability.observed_at
    assert requested == ["http://orvion-api:8000/ready"]

    wrong_tenant = {**values, "organization_id": uuid4()}
    unavailable = asyncio.run(provider.observe(**wrong_tenant))
    assert unavailable.current_health == "UNKNOWN"
    assert requested == ["http://orvion-api:8000/ready"]
    client.close()


def test_local_probe_rejects_unapproved_host_without_network_request():
    called = False

    def handler(_request):
        nonlocal called
        called = True
        return httpx.Response(200)

    values = scope()
    key = LocalHealthTelemetryProvider.scope_key(**values)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = LocalHealthTelemetryProvider(
        client,
        sources_json=json.dumps({key: "http://169.254.169.254/metadata"}),
        allowed_hosts=("orvion-api",),
        allow_http=True,
        timeout_seconds=1,
        freshness_seconds=30,
    )
    result = asyncio.run(provider.observe(**values))
    assert result.availability.state == "UNAVAILABLE"
    assert "not authorized" in result.availability.reason
    assert called is False
    client.close()


class Connections:
    def __init__(self, organization_id, connection):
        self.organization_id = organization_id
        self.connection = connection

    def authorize_resource_operation(
        self, organization_id, connection_id, subscription_id
    ):
        assert organization_id == self.organization_id
        assert connection_id == self.connection.id
        assert subscription_id == "subscription-a"
        return self.connection


class AzureTransport:
    def get_resource(self, _connection, resource_id, _api_version):
        if "/jobs/" in resource_id.casefold():
            return {"properties": {"provisioningState": "Succeeded"}}
        return {
            "properties": {
                "provisioningState": "Succeeded",
                "latestReadyRevisionName": "orders--abc",
            }
        }

    def list_resources(self, _connection, resource_id, _api_version):
        assert resource_id.endswith("/revisions")
        return [
            {
                "name": "orders--abc",
                "properties": {"healthState": "Healthy"},
            }
        ]

    def query_metrics(
        self, _connection, resource_id, metric_names, timespan, interval="PT1M"
    ):
        assert resource_id.endswith("/containerApps/orders")
        assert "Replicas" in metric_names
        assert "/" in timespan
        assert interval == "PT1M"
        return {
            "value": [
                {
                    "name": {"value": "Replicas"},
                    "unit": "Count",
                    "timeseries": [
                        {
                            "data": [
                                {
                                    "timeStamp": datetime.now(UTC).isoformat(),
                                    "average": 2,
                                }
                            ]
                        }
                    ],
                }
            ]
        }


class HealthAzureTransport(AzureTransport):
    def __init__(self):
        self.timespan = None

    def get_resource(self, connection, resource_id, api_version):
        resource = super().get_resource(connection, resource_id, api_version)
        if "/jobs/" not in resource_id.casefold():
            resource["properties"]["configuration"] = {
                "ingress": {"fqdn": "orders.example.test"}
            }
        return resource

    def query_metrics(
        self, connection, resource_id, metric_names, timespan, interval="PT1M"
    ):
        self.timespan = timespan
        return super().query_metrics(
            connection, resource_id, metric_names, timespan, interval
        )


def azure_binding(connection_id, component_id):
    base = "/subscriptions/subscription-a/resourceGroups/rg-observed/providers"
    return {
        "environment": "prod",
        "component_id": str(component_id),
        "azure_connection_id": str(connection_id),
        "subscription_id": "subscription-a",
        "resource_group": "rg-observed",
        "container_app_resource_id": f"{base}/Microsoft.App/containerApps/orders",
        "managed_environment_resource_id": (
            f"{base}/Microsoft.App/managedEnvironments/prod"
        ),
        "migrations": [
            {"job_resource_id": f"{base}/Microsoft.App/jobs/orders-migrate"}
        ],
    }


def test_azure_provider_uses_tenant_connection_and_returns_live_aca_evidence():
    organization_id, project_id, component_id = uuid4(), uuid4(), uuid4()
    connection = SimpleNamespace(id=uuid4())
    provider = AzureContainerAppsTelemetryProvider(
        Connections(organization_id, connection),
        AzureTransport(),
        freshness_seconds=45,
    )
    now = datetime.now(UTC)
    result = asyncio.run(
        provider.observe(
            organization_id=organization_id,
            project_id=project_id,
            environment="prod",
            component_id=component_id,
            binding=azure_binding(connection.id, component_id),
            start=now - timedelta(minutes=15),
            end=now,
        )
    )
    assert result.current_health == "HEALTHY"
    assert result.active_revision == "orders--abc"
    assert result.metrics["Replicas"].value == 2
    assert result.availability.state == "AVAILABLE"
    assert result.related_jobs[0].state == "Succeeded"


def test_azure_provider_uses_bound_https_health_path_and_azure_time_format():
    organization_id, component_id = uuid4(), uuid4()
    connection = SimpleNamespace(id=uuid4())
    binding = azure_binding(connection.id, component_id)
    binding["runtime"] = {"health_path": "/ready"}
    transport = HealthAzureTransport()
    requested = []

    def health(request):
        requested.append(str(request.url))
        return httpx.Response(200)

    client = httpx.Client(transport=httpx.MockTransport(health))
    provider = AzureContainerAppsTelemetryProvider(
        Connections(organization_id, connection),
        transport,
        client=client,
        probe_timeout_seconds=1,
        freshness_seconds=45,
    )
    now = datetime.now(UTC)
    result = asyncio.run(
        provider.observe(
            organization_id=organization_id,
            project_id=uuid4(),
            environment="prod",
            component_id=component_id,
            binding=binding,
            start=now - timedelta(minutes=15),
            end=now,
        )
    )
    assert result.current_health == "HEALTHY"
    assert result.availability.source == "azure_container_apps_https_health"
    assert requested == ["https://orders.example.test/ready"]
    assert "+00:00" not in transport.timespan
    assert transport.timespan.count("Z") == 2
    client.close()


def test_azure_provider_rejects_unbound_health_url_without_request():
    organization_id, component_id = uuid4(), uuid4()
    connection = SimpleNamespace(id=uuid4())
    binding = azure_binding(connection.id, component_id)
    binding["runtime"] = {"health_path": "https://attacker.test/ready"}
    called = False

    def health(_request):
        nonlocal called
        called = True
        return httpx.Response(200)

    client = httpx.Client(transport=httpx.MockTransport(health))
    provider = AzureContainerAppsTelemetryProvider(
        Connections(organization_id, connection),
        HealthAzureTransport(),
        client=client,
        freshness_seconds=45,
    )
    now = datetime.now(UTC)
    result = asyncio.run(
        provider.observe(
            organization_id=organization_id,
            project_id=uuid4(),
            environment="prod",
            component_id=component_id,
            binding=binding,
            start=now - timedelta(minutes=15),
            end=now,
        )
    )
    assert result.current_health == "DEGRADED"
    assert result.availability.reason == "Configured ACA health target is invalid"
    assert called is False
    client.close()


def test_azure_provider_rejects_resource_outside_authorized_binding():
    organization_id, component_id = uuid4(), uuid4()
    connection = SimpleNamespace(id=uuid4())
    binding = azure_binding(connection.id, component_id)
    binding["container_app_resource_id"] = str(
        binding["container_app_resource_id"]
    ).replace("rg-observed", "foreign-rg")
    provider = AzureContainerAppsTelemetryProvider(
        Connections(organization_id, connection),
        AzureTransport(),
        freshness_seconds=45,
    )
    now = datetime.now(UTC)
    result = asyncio.run(
        provider.observe(
            organization_id=organization_id,
            project_id=uuid4(),
            environment="prod",
            component_id=component_id,
            binding=binding,
            start=now - timedelta(minutes=15),
            end=now,
        )
    )
    assert result.current_health == "UNKNOWN"
    assert result.availability.state == "UNAVAILABLE"
    assert "outside" in result.availability.reason


def test_azure_metrics_transport_uses_existing_bearer_authentication():
    observed = {}

    def handler(request):
        observed["authorization"] = request.headers.get("Authorization")
        observed["path"] = request.url.path
        observed["url"] = str(request.url)
        return httpx.Response(200, json={"value": []})

    class Discovery(AzureRestDiscovery):
        def _connection_token(self, _connection, audience=None):
            assert audience is None
            return "managed-token"

    client = httpx.Client(transport=httpx.MockTransport(handler))
    discovery = Discovery(
        client,
        management_endpoint="https://management.azure.com",
        allow_local_cli=False,
        federated_token_file=None,
    )
    resource_id = (
        "/subscriptions/sub/resourceGroups/rg/providers/"
        "Microsoft.App/containerApps/orders"
    )
    result = discovery.query_metrics(
        SimpleNamespace(), resource_id, ("Replicas",), "2026-10-29T00:00:00Z/PT5M"
    )
    assert result == {"value": []}
    assert observed["authorization"] == "Bearer managed-token"
    assert observed["path"].endswith("/providers/microsoft.insights/metrics")
    assert "metricnamespace=Microsoft.App%2Fcontainerapps" in observed["url"]
    client.close()

