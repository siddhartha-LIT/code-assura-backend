from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.auth.sessions import SessionRecord, digest_csrf_token, digest_session_token
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.core.exceptions import EntityNotFoundError, OperationNotReadyError
from app.crud.memory import InMemoryPipelineRepository, InMemoryProjectRepository
from app.crud.memory_azure import InMemoryAzureConnectionStore
from app.crud.memory_deployment import InMemoryDeploymentStore
from app.domain.deployments import DeploymentEnvironment, DeploymentStrategyKind
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnection,
    AzureConnectionStatus,
    AzureResource,
)
from app.main import create_app
from app.services.azure_connection_service import AzureConnectionService
from app.services.deployment_service import DeploymentConfigurationService
from app.services.pipeline_service import PipelineService
from app.services.project_service import ProjectService


class Provider:
    subscription = "subscription-a"
    group = "dev-rg"
    environment_id = (
        "/subscriptions/subscription-a/resourceGroups/dev-rg/providers/"
        "Microsoft.App/managedEnvironments/dev-env"
    )

    def subscriptions(self, _connection):
        return (
            AzureResource(
                self.subscription,
                "Engineering",
                "Microsoft.Resources/subscriptions",
                subscription_id=self.subscription,
            ),
        )

    def resource_groups(self, _connection, _subscription):
        return (
            AzureResource(
                "/subscriptions/subscription-a/resourceGroups/dev-rg",
                self.group,
                "Microsoft.Resources/resourceGroups",
                resource_group=self.group,
                subscription_id=self.subscription,
            ),
        )

    def registries(self, _connection, _subscription):
        return (
            AzureResource(
                "/subscriptions/subscription-a/resourceGroups/dev-rg/providers/Microsoft.ContainerRegistry/registries/devacr",
                "devacr",
                "Microsoft.ContainerRegistry/registries",
                resource_group=self.group,
                subscription_id=self.subscription,
            ),
        )

    def container_app_environments(self, _connection, _subscription):
        return (
            AzureResource(
                self.environment_id,
                "dev-env",
                "Microsoft.App/managedEnvironments",
                resource_group=self.group,
                subscription_id=self.subscription,
            ),
        )

    def container_apps(self, _connection, _subscription):
        return (
            AzureResource(
                "/subscriptions/subscription-a/resourceGroups/dev-rg/providers/Microsoft.App/containerApps/api",
                "api",
                "Microsoft.App/containerApps",
                resource_group=self.group,
                subscription_id=self.subscription,
                properties={"environmentId": self.environment_id},
            ),
        )


def services():
    organization_id = uuid4()
    azure_store = InMemoryAzureConnectionStore()
    connection = AzureConnection(
        organization_id=organization_id,
        name="Azure DEV",
        tenant_id=str(uuid4()),
        authentication_method=AzureAuthenticationMethod.WORKLOAD_IDENTITY,
        client_id=str(uuid4()),
        default_subscription_id=Provider.subscription,
        status=AzureConnectionStatus.CONNECTED,
    )
    azure_store.add(connection)
    service = DeploymentConfigurationService(
        InMemoryDeploymentStore(), AzureConnectionService(azure_store, Provider())
    )
    return organization_id, connection, service


def target_values(connection):
    return {
        "azure_connection_id": connection.id,
        "subscription_id": Provider.subscription,
        "resource_group": Provider.group,
        "acr_resource_id": (
            "/subscriptions/subscription-a/resourceGroups/dev-rg/providers/"
            "Microsoft.ContainerRegistry/registries/devacr"
        ),
        "container_app_environment_resource_id": Provider.environment_id,
        "container_app_resource_id": (
            "/subscriptions/subscription-a/resourceGroups/dev-rg/providers/"
            "Microsoft.App/containerApps/api"
        ),
        "environment": DeploymentEnvironment.DEV,
    }


def test_target_is_tenant_scoped_and_uses_discovered_resource_relationships():
    organization_id, connection, service = services()
    pipeline_id, project_id = uuid4(), uuid4()
    target = service.save_target(
        organization_id=organization_id,
        project_id=project_id,
        pipeline_id=pipeline_id,
        created_by_user_id=uuid4(),
        **target_values(connection),
    )
    assert service.get_target(organization_id, pipeline_id, target.id) == target
    with pytest.raises(EntityNotFoundError):
        service.get_target(uuid4(), pipeline_id, target.id)
    with pytest.raises(OperationNotReadyError, match="not accessible"):
        service.save_target(
            organization_id=organization_id,
            project_id=project_id,
            pipeline_id=uuid4(),
            created_by_user_id=uuid4(),
            **{**target_values(connection), "container_app_resource_id": "/invalid"},
        )


def test_target_accepts_authorized_cross_resource_group_environment():
    organization_id, connection, service = services()
    environment_id = (
        "/subscriptions/subscription-a/resourceGroups/shared-rg/providers/"
        "Microsoft.App/managedEnvironments/dev-env"
    )
    service._azure._provider.environment_id = environment_id
    values = target_values(connection)
    values["container_app_environment_resource_id"] = environment_id

    target = service.save_target(
        organization_id=organization_id,
        project_id=uuid4(),
        pipeline_id=uuid4(),
        created_by_user_id=uuid4(),
        **values,
    )

    assert target.container_app_environment_resource_id == environment_id


def test_cd_versions_are_append_only_and_strategy_capabilities_are_honest():
    organization_id, connection, service = services()
    pipeline_id = uuid4()
    target = service.save_target(
        organization_id=organization_id,
        project_id=uuid4(),
        pipeline_id=pipeline_id,
        created_by_user_id=uuid4(),
        **target_values(connection),
    )
    values = dict(
        organization_id=organization_id,
        pipeline_id=pipeline_id,
        created_by_user_id=uuid4(),
        deployment_target_id=target.id,
        environment=DeploymentEnvironment.DEV,
        strategy_key=DeploymentStrategyKind.SINGLE_REVISION,
        strategy_version=1,
        release_digest=None,
        migration_policy=None,
        health_policy={"required": True, "path": "/ready", "timeout_seconds": 60},
        approval_policy={
            "required_before_deploy": False,
            "required_before_promotion": True,
        },
    )
    assert service.publish_configuration(**values).version == 1
    assert service.publish_configuration(**values).version == 2
    strategies = {item.key: item for item in service.strategies()}
    assert (
        strategies[DeploymentStrategyKind.SINGLE_REVISION].execution_available is True
    )
    assert strategies[DeploymentStrategyKind.BLUE_GREEN].execution_available is False
    assert strategies[DeploymentStrategyKind.CANARY].execution_available is False


def test_release_critical_template_steps_are_blocking():
    content = (
        Path(__file__).parents[2] / "app" / "templates" / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    for step in (
        "publish_image",
        "record_image_digest",
        "precheck_dev_deployment",
        "precheck_dev_migration",
        "run_dev_migration",
        "verify_dev_migration",
        "deploy_immutable_image",
        "verify_revision",
        "validate_deployment_status",
        "application_health_check",
        "verify_dev_approval",
        "finalize_dev_deployment",
    ):
        block = content.split(f"- name: {step}", 1)[1].split("- name:", 1)[0]
        assert "continue_on_error: false" in block


class SessionStore:
    def __init__(self, record: SessionRecord) -> None:
        self.record = record

    async def get_by_token_digest(self, token_digest: str):
        return self.record if token_digest == self.record.token_digest else None


def authenticated_headers(app, organization_id):
    token, csrf = f"session-{uuid4()}", f"csrf-{uuid4()}"
    now = datetime.now(UTC)
    principal = AuthenticatedPrincipal(
        subject=str(uuid4()),
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({Role.ORGANIZATION_OWNER.value}),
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
    return {
        "Cookie": f"{app.state.auth_cookie_name}={token}",
        "X-CSRF-Token": csrf,
    }


def test_cd_api_denies_unauthenticated_cross_tenant_and_missing_csrf(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    organization_id, connection, deployment_service = services()
    projects_store = InMemoryProjectRepository()
    pipelines_store = InMemoryPipelineRepository()
    projects = ProjectService(projects_store)
    pipelines = PipelineService(pipelines_store, projects_store)
    project = projects.create_for_organization(organization_id, "Pilot")
    pipeline = pipelines.create(project.id, "DEV pilot")
    app = create_app(
        ApplicationContainer(
            projects=projects,
            pipelines=pipelines,
            deployments=deployment_service,
        )
    )
    with TestClient(app) as client:
        path = f"/api/v1/pipelines/{pipeline.id}/deployment-targets"
        payload = {
            **target_values(connection),
            "azure_connection_id": str(connection.id),
            "environment": "dev",
        }
        assert client.get(path).status_code == 401
        other_tenant = authenticated_headers(app, uuid4())
        assert client.get(path, headers=other_tenant).status_code == 404
        owner = authenticated_headers(app, organization_id)
        no_csrf = {"Cookie": owner["Cookie"]}
        assert client.post(path, json=payload, headers=no_csrf).status_code == 403
        created = client.post(path, json=payload, headers=owner)
        assert created.status_code == 201
