import subprocess
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.auth.sessions import (
    SessionRecord,
    digest_csrf_token,
    digest_session_token,
)
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.crud.crud_azure import SqlAzureConnectionStore
from app.crud.memory_azure import InMemoryAzureConnectionStore
from app.db.base import IntegrationsBase
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnection,
    AzureResource,
)
from app.main import create_app
from app.services.azure_connection_service import AzureConnectionService
from app.services.integrations.azure_provider import (
    AzureProviderError,
    AzureRestDiscovery,
)


class StubAzureProvider:
    def __init__(self) -> None:
        self.failure: AzureProviderError | None = None
        self.subscription = AzureResource(
            id="subscription-a",
            name="Engineering",
            resource_type="Microsoft.Resources/subscriptions",
            subscription_id="subscription-a",
            properties={"state": "Enabled"},
        )

    def _result(self, resource_type: str) -> tuple[AzureResource, ...]:
        if self.failure:
            raise self.failure
        if resource_type == "Microsoft.Resources/subscriptions":
            return (self.subscription,)
        return (
            AzureResource(
                id=f"/subscriptions/subscription-a/{resource_type}/resource-a",
                name="resource-a",
                resource_type=resource_type,
                location="centralindia",
                subscription_id="subscription-a",
            ),
        )

    def subscriptions(self, _connection: AzureConnection):
        return self._result("Microsoft.Resources/subscriptions")

    def resource_groups(self, _connection: AzureConnection, _subscription_id: str):
        return self._result("Microsoft.Resources/resourceGroups")

    def registries(self, _connection: AzureConnection, _subscription_id: str):
        return self._result("Microsoft.ContainerRegistry/registries")

    def container_apps(self, _connection: AzureConnection, _subscription_id: str):
        return self._result("Microsoft.App/containerApps")

    def container_app_environments(
        self, _connection: AzureConnection, _subscription_id: str
    ):
        return self._result("Microsoft.App/managedEnvironments")

    def container_app_jobs(self, _connection: AzureConnection, _subscription_id: str):
        return self._result("Microsoft.App/jobs")


def test_cross_resource_group_environment_is_resolved_from_authorized_app(
    monkeypatch,
) -> None:
    subscription = "subscription-a"
    environment_id = (
        f"/subscriptions/{subscription}/resourceGroups/rg-pace-tracker/"
        "providers/Microsoft.App/managedEnvironments/cae-pace-uat"
    )

    def arm(request: httpx.Request) -> httpx.Response:
        path = request.url.path.casefold()
        if path.endswith("/providers/microsoft.app/managedenvironments"):
            return httpx.Response(200, json={"value": []})
        if path.endswith("/providers/microsoft.app/containerapps"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": (
                                f"/subscriptions/{subscription}/resourceGroups/rg-qaops/"
                                "providers/Microsoft.App/containerApps/backend"
                            ),
                            "name": "backend",
                            "type": "Microsoft.App/containerApps",
                            "properties": {"environmentId": environment_id},
                        }
                    ]
                },
            )
        if path == environment_id.casefold():
            return httpx.Response(
                200,
                json={
                    "id": environment_id,
                    "name": "cae-pace-uat",
                    "type": "Microsoft.App/managedEnvironments",
                    "location": "centralindia",
                    "properties": {"provisioningState": "Succeeded"},
                },
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(arm)) as client:
        provider = AzureRestDiscovery(
            client,
            management_endpoint="https://management.azure.com",
            allow_local_cli=True,
            federated_token_file=None,
        )
        monkeypatch.setattr(provider, "_connection_token", lambda _connection: "token")
        resources = provider.container_app_environments(_cli_connection(), subscription)

    assert [(item.name, item.resource_group) for item in resources] == [
        ("cae-pace-uat", "rg-pace-tracker")
    ]


def _cli_connection() -> AzureConnection:
    return AzureConnection(
        organization_id=uuid4(),
        name="Local Azure CLI",
        tenant_id=str(uuid4()),
        authentication_method=AzureAuthenticationMethod.AZURE_CLI,
    )


def _workload_connection(client_id: str) -> AzureConnection:
    return AzureConnection(
        organization_id=uuid4(),
        name="Test service principal",
        tenant_id=str(uuid4()),
        client_id=client_id,
        authentication_method=AzureAuthenticationMethod.WORKLOAD_IDENTITY,
    )


def test_matching_client_uses_docker_secret_client_credential(
    tmp_path, monkeypatch
) -> None:
    client_id = str(uuid4())
    secret_file = tmp_path / "azure_client_secret"
    secret_file.write_text("test-secret\n", encoding="utf-8")
    captured = {}

    class Credential:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def close(self):
            captured["closed"] = True

    monkeypatch.setattr(
        "app.services.integrations.azure_provider.ClientSecretCredential", Credential
    )
    connection = _workload_connection(client_id)
    provider = AzureRestDiscovery(
        httpx.Client(),
        management_endpoint="https://management.azure.com",
        allow_local_cli=False,
        federated_token_file=None,
        service_principal_client_id=client_id,
        client_secret_file=str(secret_file),
    )
    with provider._credential(connection):
        pass

    assert captured == {
        "tenant_id": connection.tenant_id,
        "client_id": client_id,
        "client_secret": "test-secret",
        "closed": True,
    }
    provider._client.close()


def test_service_principal_secret_file_errors_do_not_expose_path(tmp_path) -> None:
    client_id = str(uuid4())
    missing = tmp_path / "must-not-appear"
    provider = AzureRestDiscovery(
        httpx.Client(),
        management_endpoint="https://management.azure.com",
        allow_local_cli=False,
        federated_token_file=None,
        service_principal_client_id=client_id,
        client_secret_file=str(missing),
    )
    try:
        with provider._credential(_workload_connection(client_id)):
            pass
    except AzureProviderError as exc:
        assert exc.code == "CLIENT_SECRET_UNAVAILABLE"
        assert str(missing) not in exc.safe_message
    else:
        raise AssertionError("expected unavailable Docker secret")
    finally:
        provider._client.close()


def test_matching_service_principal_uses_bounded_http_token_request(tmp_path) -> None:
    client_id = str(uuid4())
    secret_file = tmp_path / "azure_client_secret"
    secret_file.write_text("test-secret", encoding="utf-8")

    def identity(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "login.microsoftonline.com"
        assert b"client_secret=test-secret" in request.content
        return httpx.Response(
            200, json={"access_token": "safe-token", "expires_in": 3600}
        )

    with httpx.Client(transport=httpx.MockTransport(identity), timeout=2) as client:
        provider = AzureRestDiscovery(
            client,
            management_endpoint="https://management.azure.com",
            allow_local_cli=False,
            federated_token_file=None,
            service_principal_client_id=client_id,
            client_secret_file=str(secret_file),
        )
        token = provider._connection_token(_workload_connection(client_id))

    assert token == "safe-token"


def test_other_workload_identity_keeps_federated_credential(
    tmp_path, monkeypatch
) -> None:
    token_file = tmp_path / "federated-token"
    token_file.write_text("projected-token", encoding="utf-8")
    captured = {}

    class Credential:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def close(self):
            captured["closed"] = True

    monkeypatch.setattr(
        "app.services.integrations.azure_provider.WorkloadIdentityCredential",
        Credential,
    )
    connection = _workload_connection(str(uuid4()))
    provider = AzureRestDiscovery(
        httpx.Client(),
        management_endpoint="https://management.azure.com",
        allow_local_cli=False,
        federated_token_file=str(token_file),
        service_principal_client_id=str(uuid4()),
        client_secret_file="unused",
    )
    with provider._credential(connection):
        pass

    assert captured == {
        "tenant_id": connection.tenant_id,
        "client_id": connection.client_id,
        "token_file_path": str(token_file),
        "closed": True,
    }
    provider._client.close()


def test_cli_token_timeout_is_bounded_and_safe(monkeypatch) -> None:
    provider = AzureRestDiscovery(
        httpx.Client(),
        management_endpoint="https://management.azure.com",
        allow_local_cli=True,
        cli_process_timeout_seconds=2,
        federated_token_file=None,
    )
    monkeypatch.setattr(
        "app.services.integrations.azure_provider.shutil.which",
        lambda _name: "C:/Azure/az.cmd",
    )

    def timeout(*_args, **kwargs):
        assert kwargs["timeout"] == 2
        raise subprocess.TimeoutExpired("az", 2)

    monkeypatch.setattr(
        "app.services.integrations.azure_provider.subprocess.run", timeout
    )
    try:
        provider.subscriptions(_cli_connection())
    except AzureProviderError as exc:
        assert exc.code == "AZURE_CLI_TIMEOUT"
        assert "accessToken" not in exc.safe_message
    else:
        raise AssertionError("expected Azure CLI timeout")
    finally:
        provider._client.close()


def test_arm_timeout_has_distinct_safe_error(monkeypatch) -> None:
    def timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    client = httpx.Client(transport=httpx.MockTransport(timeout))
    provider = AzureRestDiscovery(
        client,
        management_endpoint="https://management.azure.com",
        allow_local_cli=True,
        federated_token_file=None,
    )
    monkeypatch.setattr(provider, "_connection_token", lambda _connection: "secret")
    try:
        provider.subscriptions(_cli_connection())
    except AzureProviderError as exc:
        assert exc.code == "AZURE_REQUEST_TIMEOUT"
        assert "secret" not in exc.safe_message
    else:
        raise AssertionError("expected ARM timeout")
    finally:
        client.close()


def test_log_analytics_query_is_read_only_and_uses_log_audience(monkeypatch) -> None:
    captured = {}

    def logs(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["body"] = request.content
        return httpx.Response(200, json={"tables": []})

    with httpx.Client(transport=httpx.MockTransport(logs)) as client:
        provider = AzureRestDiscovery(
            client,
            management_endpoint="https://management.azure.com",
            allow_local_cli=True,
            federated_token_file=None,
        )
        audiences = []
        monkeypatch.setattr(
            provider,
            "_connection_token",
            lambda _connection, audience=None: audiences.append(audience) or "token",
        )
        payload = provider.query_logs(
            _cli_connection(), "workspace-123", "print value=1", "PT30M"
        )

    assert payload == {"tables": []}
    assert audiences == ["https://api.loganalytics.io"]
    assert captured["method"] == "POST"
    assert "/v1/workspaces/workspace-123/query" in captured["url"]


def test_log_analytics_token_cache_is_scoped_to_its_audience(monkeypatch) -> None:
    client_id = str(uuid4())
    provider = AzureRestDiscovery(
        httpx.Client(),
        management_endpoint="https://management.azure.com",
        allow_local_cli=False,
        federated_token_file=None,
        service_principal_client_id=client_id,
        client_secret_file="unused",
    )
    audiences = []
    monkeypatch.setattr(
        provider,
        "_service_principal_token",
        lambda _connection, audience=None: (
            audiences.append(audience) or "log-token",
            int(datetime.now(UTC).timestamp()) + 3600,
        ),
    )

    token = provider._connection_token(
        _workload_connection(client_id), "https://api.loganalytics.azure.com"
    )

    assert token == "log-token"
    assert audiences == ["https://api.loganalytics.azure.com"]
    provider._client.close()


class SessionStore:
    def __init__(self, record: SessionRecord) -> None:
        self.record = record

    async def get_by_token_digest(self, token_digest: str):
        return self.record if token_digest == self.record.token_digest else None


def principal(role: Role, organization_id: UUID) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        subject=f"{role.value}-{organization_id}",
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({role.value}),
    )


def session_for(user: AuthenticatedPrincipal) -> tuple[SessionRecord, str, str]:
    token = f"session-{uuid4()}"
    csrf = f"csrf-{uuid4()}"
    now = datetime.now(UTC)
    return (
        SessionRecord(
            id=uuid4(),
            token_digest=digest_session_token(token),
            principal=user,
            csrf_digest=digest_csrf_token(csrf),
            created_at=now,
            expires_at=now + timedelta(hours=1),
        ),
        token,
        csrf,
    )


def azure_payload() -> dict[str, str]:
    return {
        "name": "Platform Azure",
        "tenant_id": str(uuid4()),
        "client_id": str(uuid4()),
        "authentication_method": AzureAuthenticationMethod.WORKLOAD_IDENTITY.value,
        "default_subscription_id": "subscription-a",
    }


def test_sql_store_can_insert_without_cross_metadata_fk_resolution() -> None:
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS integrations")
        IntegrationsBase.metadata.create_all(connection)
        with Session(bind=connection) as session:
            store = SqlAzureConnectionStore(session)
            organization_id = uuid4()
            store.add(
                AzureConnection(
                    organization_id=organization_id,
                    created_by_user_id=uuid4(),
                    name="Local Azure CLI",
                    tenant_id=str(uuid4()),
                    authentication_method=AzureAuthenticationMethod.AZURE_CLI,
                    default_subscription_id=str(uuid4()),
                )
            )

            items, total = store.list_for_organization(organization_id, 0, 25)
            assert total == 1
            assert items[0].authentication_method is AzureAuthenticationMethod.AZURE_CLI


def build_client(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    provider = StubAzureProvider()
    service = AzureConnectionService(InMemoryAzureConnectionStore(), provider)
    app = create_app(ApplicationContainer(azure_connections=service))
    client = TestClient(app)
    return client, app, provider


def authenticate(app, user: AuthenticatedPrincipal):
    record, token, csrf = session_for(user)
    app.state.auth_sessions = SessionStore(record)
    return {
        "Cookie": f"{app.state.auth_cookie_name}={token}",
        "X-CSRF-Token": csrf,
    }


def test_azure_api_requires_authentication_permission_and_csrf(monkeypatch) -> None:
    client, app, _provider = build_client(monkeypatch)
    try:
        assert client.get("/api/v1/azure/connections").status_code == 401

        organization_id = uuid4()
        developer_headers = authenticate(
            app, principal(Role.DEVELOPER, organization_id)
        )
        assert (
            client.get(
                "/api/v1/azure/connections", headers=developer_headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/azure/connections",
                json=azure_payload(),
                headers=developer_headers,
            ).status_code
            == 403
        )

        owner_headers = authenticate(
            app, principal(Role.ORGANIZATION_OWNER, organization_id)
        )
        without_csrf = {"Cookie": owner_headers["Cookie"]}
        assert (
            client.post(
                "/api/v1/azure/connections",
                json=azure_payload(),
                headers=without_csrf,
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/azure/connections",
                json=azure_payload(),
                headers=owner_headers,
            ).status_code
            == 201
        )
    finally:
        client.close()


def test_connections_are_tenant_scoped_and_secrets_are_rejected(monkeypatch) -> None:
    client, app, _provider = build_client(monkeypatch)
    try:
        organization_a = uuid4()
        owner_a = authenticate(app, principal(Role.ORGANIZATION_OWNER, organization_a))
        rejected = client.post(
            "/api/v1/azure/connections",
            json={**azure_payload(), "client_secret": "must-not-be-stored"},
            headers=owner_a,
        )
        assert rejected.status_code == 422

        created = client.post(
            "/api/v1/azure/connections",
            json=azure_payload(),
            headers=owner_a,
        )
        assert created.status_code == 201
        connection_id = created.json()["id"]
        assert "secret" not in created.text.casefold()
        assert "token" not in created.text.casefold()

        owner_b = authenticate(app, principal(Role.ORGANIZATION_OWNER, uuid4()))
        assert (
            client.get(
                f"/api/v1/azure/connections/{connection_id}",
                headers=owner_b,
            ).status_code
            == 404
        )
        assert (
            client.get("/api/v1/azure/connections", headers=owner_b).json()["total"]
            == 0
        )
    finally:
        client.close()


def test_validation_and_discovery_use_real_provider_outcomes(monkeypatch) -> None:
    client, app, provider = build_client(monkeypatch)
    try:
        headers = authenticate(app, principal(Role.ORGANIZATION_OWNER, uuid4()))
        created = client.post(
            "/api/v1/azure/connections",
            json=azure_payload(),
            headers=headers,
        ).json()
        connection_id = created["id"]

        validated = client.post(
            f"/api/v1/azure/connections/{connection_id}/validate",
            headers=headers,
        )
        assert validated.status_code == 200
        assert validated.json()["valid"] is True
        assert validated.json()["connection"]["status"] == "connected"

        registries = client.get(
            f"/api/v1/azure/connections/{connection_id}/registries",
            params={"subscription_id": "subscription-a"},
            headers=headers,
        )
        assert registries.status_code == 200
        assert registries.json()[0]["resource_type"] == (
            "Microsoft.ContainerRegistry/registries"
        )

        provider.failure = AzureProviderError(
            "AZURE_AUTHENTICATION_FAILED",
            "Azure rejected the configured workload identity",
            access_denied=True,
        )
        failed = client.post(
            f"/api/v1/azure/connections/{connection_id}/validate",
            headers=headers,
        )
        assert failed.status_code == 200
        assert failed.json()["valid"] is False
        assert failed.json()["connection"]["status"] == "error"
        assert "token" not in failed.text.casefold()
    finally:
        client.close()
