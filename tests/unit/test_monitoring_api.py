from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.auth.sessions import (
    SessionRecord,
    digest_csrf_token,
    digest_session_token,
)
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.crud.memory import InMemoryProjectRepository
from app.main import create_app
from app.services import ProjectService


class SessionStore:
    def __init__(self, record):
        self.record = record

    async def get_by_token_digest(self, token_digest):
        return self.record if token_digest == self.record.token_digest else None


def authenticate(app, organization_id, role=Role.DEVELOPER):
    token, csrf = f"session-{uuid4()}", f"csrf-{uuid4()}"
    now = datetime.now(UTC)
    principal = AuthenticatedPrincipal(
        subject=str(uuid4()),
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({role.value}),
    )
    app.state.auth_sessions = SessionStore(
        SessionRecord(
            id=uuid4(),
            token_digest=digest_session_token(token),
            principal=principal,
            csrf_digest=digest_csrf_token(csrf),
            created_at=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    return {"Cookie": f"{app.state.auth_cookie_name}={token}"}


class DeliveryEvidence:
    def __init__(self, configuration, deployments=()):
        self.configuration = configuration
        self.deployments = tuple(deployments)

    def list_configurations(self, _organization_id, _project_id):
        return (self.configuration,)

    def list_deployments(self, _organization_id, _project_id):
        return self.deployments


def binding(environment, component_id):
    return {
        "environment": environment,
        "component_id": str(component_id),
        "container_app_resource_id": (
            f"/subscriptions/test/resourceGroups/rg/providers/"
            f"Microsoft.App/containerApps/{component_id}"
        ),
        "managed_environment_resource_id": (
            "/subscriptions/test/resourceGroups/rg/providers/"
            "Microsoft.App/managedEnvironments/aca"
        ),
    }


def application():
    organization_id = uuid4()
    projects = ProjectService(InMemoryProjectRepository())
    project = projects.create_for_organization(organization_id, "Observed project")
    dev_component, custom_component = uuid4(), uuid4()
    configuration = SimpleNamespace(
        bindings=(
            binding("dev", dev_component),
            binding("customer_preview", custom_component),
        )
    )
    now = datetime.now(UTC)
    deployment = SimpleNamespace(
        id=uuid4(),
        environment=SimpleNamespace(value="dev"),
        status=SimpleNamespace(value="SUCCEEDED"),
        component_ids=(dev_component,),
        component_records=(
            {
                "component_id": str(dev_component),
                "health": "HEALTHY",
                "revision": "app--revision-1",
                "finished_at": (now - timedelta(minutes=5)).isoformat(),
            },
        ),
        updated_at=now - timedelta(minutes=5),
    )
    app = create_app(
        ApplicationContainer(
            projects=projects,
            project_delivery=DeliveryEvidence(configuration, (deployment,)),
        )
    )
    return app, organization_id, project, dev_component, custom_component


def test_monitoring_requires_auth_and_hides_cross_tenant_project(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    app, organization_id, project, _dev, _custom = application()
    with TestClient(app) as client:
        path = f"/api/v1/monitoring/overview?project_id={project.id}"
        assert client.get(path).status_code == 401
        no_tenant_access = authenticate(app, organization_id, Role.PLATFORM_ADMIN)
        assert client.get(path, headers=no_tenant_access).status_code == 403
        foreign_headers = authenticate(app, uuid4())
        assert client.get(path, headers=foreign_headers).status_code == 404
        headers = authenticate(app, organization_id)
        assert client.get(path, headers=headers).status_code == 200


def test_overview_supports_dynamic_environment_and_real_evidence_only(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    app, organization_id, project, dev_component, custom_component = application()
    with TestClient(app) as client:
        headers = authenticate(app, organization_id)
        response = client.get(
            f"/api/v1/monitoring/overview?project_id={project.id}",
            headers=headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["environments"] == ["customer_preview", "dev"]
        assert body["configured_services"] == 2
        assert body["health_observations"] == 1
        assert body["current_healthy_services"] is None
        custom = client.get(
            f"/api/v1/monitoring/services?project_id={project.id}"
            f"&environment=customer_preview&component_id={custom_component}",
            headers=headers,
        ).json()
        assert custom["total"] == 1
        assert custom["items"][0]["current_health"] == "UNKNOWN"
        assert custom["items"][0]["last_health_observation"] is None
        dev = client.get(
            f"/api/v1/monitoring/services?project_id={project.id}"
            f"&component_id={dev_component}",
            headers=headers,
        ).json()["items"][0]
        assert dev["current_health"] == "UNKNOWN"
        assert dev["last_health_observation"]["outcome"] == "HEALTHY"
        assert dev["last_health_observation"]["source"] == (
            "azure_container_apps_revision_verification"
        )


def test_service_health_is_paginated_and_time_range_is_bounded(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    app, organization_id, project, _dev, _custom = application()
    with TestClient(app) as client:
        headers = authenticate(app, organization_id)
        page = client.get(
            f"/api/v1/monitoring/services?project_id={project.id}&offset=1&limit=1",
            headers=headers,
        )
        assert page.status_code == 200
        assert page.json()["total"] == 2
        assert len(page.json()["items"]) == 1
        now = datetime.now(UTC)
        start = (now - timedelta(days=32)).isoformat()
        end = now.isoformat()
        invalid = client.get(
            f"/api/v1/monitoring/overview?project_id={project.id}"
            f"&start={start}&end={end}",
            headers=headers,
        )
        assert invalid.status_code == 422

