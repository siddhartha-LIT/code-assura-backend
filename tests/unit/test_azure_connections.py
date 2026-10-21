from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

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
from app.services.integrations.azure_provider import AzureProviderError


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
        assert client.get(
            "/api/v1/azure/connections", headers=developer_headers
        ).status_code == 200
        assert client.post(
            "/api/v1/azure/connections",
            json=azure_payload(),
            headers=developer_headers,
        ).status_code == 403

        owner_headers = authenticate(
            app, principal(Role.ORGANIZATION_OWNER, organization_id)
        )
        without_csrf = {"Cookie": owner_headers["Cookie"]}
        assert client.post(
            "/api/v1/azure/connections",
            json=azure_payload(),
            headers=without_csrf,
        ).status_code == 403
        assert client.post(
            "/api/v1/azure/connections",
            json=azure_payload(),
            headers=owner_headers,
        ).status_code == 201
    finally:
        client.close()


def test_connections_are_tenant_scoped_and_secrets_are_rejected(monkeypatch) -> None:
    client, app, _provider = build_client(monkeypatch)
    try:
        organization_a = uuid4()
        owner_a = authenticate(
            app, principal(Role.ORGANIZATION_OWNER, organization_a)
        )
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

        owner_b = authenticate(
            app, principal(Role.ORGANIZATION_OWNER, uuid4())
        )
        assert client.get(
            f"/api/v1/azure/connections/{connection_id}",
            headers=owner_b,
        ).status_code == 404
        assert client.get(
            "/api/v1/azure/connections", headers=owner_b
        ).json()["total"] == 0
    finally:
        client.close()


def test_validation_and_discovery_use_real_provider_outcomes(monkeypatch) -> None:
    client, app, provider = build_client(monkeypatch)
    try:
        headers = authenticate(
            app, principal(Role.ORGANIZATION_OWNER, uuid4())
        )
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
