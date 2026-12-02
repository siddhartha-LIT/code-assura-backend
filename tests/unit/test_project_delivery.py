import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.exceptions import OperationNotReadyError
from app.crud.memory_project_delivery import InMemoryProjectDeliveryStore
from app.domain.common.errors import DomainValidationError
from app.domain.integrations.azure import AzureResource
from app.domain.project_delivery import (
    BundleItem,
    DeliveryEnvironment,
    DeploymentStatus,
    ProjectDeployment,
    ProjectReleaseBundle,
)
from app.schemas.project_delivery import ProjectCDConfigurationWrite
from app.services.project_delivery_service import ProjectDeliveryService


def _binding(environment, component_id, *, database=None, owner=None):
    migration = []
    if database:
        migration = [
            {
                "database_target_id": database,
                "job_resource_id": f"/jobs/{component_id}",
                "owner_component_id": owner or component_id,
                "secret_reference": f"kv:{component_id}",
            }
        ]
    return {
        "environment": environment,
        "component_id": component_id,
        "azure_connection_id": uuid4(),
        "subscription_id": "sub",
        "resource_group": f"rg-{environment}",
        "managed_environment_resource_id": f"/managedEnvironments/{environment}",
        "container_app_resource_id": f"/containerApps/{component_id}-{environment}",
        "registry_resource_id": "/registries/shared",
        "runtime": {
            "cpu": 0.5,
            "memory": "1Gi",
            "min_replicas": 1,
            "max_replicas": 3,
            "ingress": "internal",
            "target_port": 8080,
            "health_path": "/ready",
        },
        "migrations": migration,
    }


def test_prod_execution_requires_current_explicit_grant():
    org, project, creator, actor, component = (uuid4() for _ in range(5))
    deployment = ProjectDeployment(
        organization_id=org,
        project_id=project,
        bundle_id=uuid4(),
        configuration_id=uuid4(),
        environment=DeliveryEnvironment.PROD,
        status=DeploymentStatus.BLOCKED,
        component_ids=(component,),
        component_records=(),
        migration_records=(),
        blockers=("explicit scoped PROD deployment grant is required",),
        idempotency_key_hash="test",
        created_by_user_id=creator,
    )

    class Store:
        current = deployment

        def get_deployment(self, *_args):
            return self.current

        def get_configuration(self, *_args):
            return object()

        def update_deployment(self, value):
            self.current = value

    class Access:
        allowed = False

        def prod_authorized(self, organization_id, user_id, project_id, components):
            assert (organization_id, user_id, project_id, components) == (
                org,
                actor,
                str(project),
                [str(component)],
            )
            return self.allowed

    store, access = Store(), Access()
    service = ProjectDeliveryService(store, None, None, None, None, None)
    service._project = lambda *_args: None
    service.bind_scoped_access(access)
    with pytest.raises(OperationNotReadyError, match="explicit scoped PROD"):
        asyncio.run(
            service.execute_deployment(org, project, deployment.id, actor_user_id=actor)
        )
    assert store.current.status is DeploymentStatus.BLOCKED

    access.allowed = True

    async def execute(value, _configuration, observer=None):
        assert value.status is DeploymentStatus.PENDING
        return SimpleNamespace(status=DeploymentStatus.FAILED)

    service._deployment_executor.execute = execute
    asyncio.run(
        service.execute_deployment(org, project, deployment.id, actor_user_id=actor)
    )
    assert store.current.blockers == ()


def test_blank_health_path_is_saved_as_tcp_health_configuration() -> None:
    component_id = uuid4()
    binding = _binding("dev", component_id)
    binding["runtime"]["health_path"] = ""

    payload = ProjectCDConfigurationWrite.model_validate(
        {
            "environments": ["dev"],
            "component_ids": [component_id],
            "bindings": [binding],
        }
    )

    assert payload.bindings[0].runtime.health_path is None


def test_five_components_share_managed_environment_and_registry() -> None:
    components = [uuid4() for _ in range(5)]
    payload = ProjectCDConfigurationWrite.model_validate(
        {
            "environments": ["dev", "qa", "pre_prod", "prod"],
            "component_ids": components,
            "bindings": [
                _binding(environment, component)
                for environment in ("dev", "qa", "pre_prod", "prod")
                for component in components
            ],
        }
    )
    assert len(payload.bindings) == 20
    assert (
        len(
            {
                item.managed_environment_resource_id
                for item in payload.bindings
                if item.environment.value == "dev"
            }
        )
        == 1
    )
    assert {item.registry_resource_id for item in payload.bindings} == {
        "/registries/shared"
    }


@pytest.mark.parametrize(
    "environments",
    [
        ["dev"],
        ["dev", "qa", "uat", "prod"],
        ["dev", "qa", "pre_prod", "prod"],
        ["dev", "uat", "prod"],
        ["dev", "pre_prod", "prod"],
    ],
)
def test_approved_environment_profiles_preserve_canonical_order(environments):
    component_id = uuid4()
    payload = ProjectCDConfigurationWrite.model_validate(
        {
            "environments": environments,
            "component_ids": [component_id],
            "bindings": [_binding(item, component_id) for item in environments],
        }
    )

    assert [item.value for item in payload.environments] == environments


def test_unapproved_or_out_of_order_environment_profile_is_rejected():
    component_id = uuid4()
    environments = ["dev", "prod", "qa", "uat"]

    with pytest.raises(ValueError, match="approved canonical delivery profile"):
        ProjectCDConfigurationWrite.model_validate(
            {
                "environments": environments,
                "component_ids": [component_id],
                "bindings": [_binding(item, component_id) for item in environments],
            }
        )


@pytest.mark.parametrize(
    ("strategy", "percentage", "expected"),
    [("blue_green", None, None), ("canary", None, 10), ("ab", None, 50)],
)
def test_project_configuration_strategy_defaults(strategy, percentage, expected):
    component_id = uuid4()
    binding = _binding("dev", component_id)
    binding["strategy"] = strategy
    binding["traffic_percentage"] = percentage

    payload = ProjectCDConfigurationWrite.model_validate(
        {
            "environments": ["dev"],
            "component_ids": [component_id],
            "bindings": [binding],
        }
    )

    assert payload.bindings[0].traffic_percentage == expected


def test_advanced_strategy_lifecycle_defaults_are_persisted():
    component_id = uuid4()
    canary = _binding("dev", component_id)
    canary["strategy"] = "canary"
    ab = _binding("qa", component_id)
    ab["strategy"] = "ab"
    payload = ProjectCDConfigurationWrite.model_validate(
        {
            "environments": ["dev", "qa", "uat", "prod"],
            "component_ids": [component_id],
            "bindings": [
                canary,
                ab,
                _binding("uat", component_id),
                _binding("prod", component_id),
            ],
        }
    )

    assert payload.bindings[0].traffic_steps == [10, 25, 50, 100]
    assert payload.bindings[0].interval_seconds == 600
    assert payload.bindings[1].experiment_duration_seconds == 604800


def test_matrix_rejects_missing_component_target() -> None:
    components = [uuid4(), uuid4()]
    with pytest.raises(ValidationError, match="every selected environment/component"):
        ProjectCDConfigurationWrite.model_validate(
            {
                "environments": ["dev"],
                "component_ids": components,
                "bindings": [_binding("dev", components[0])],
            }
        )


def test_dependency_cycle_is_rejected() -> None:
    first, second = uuid4(), uuid4()
    with pytest.raises(ValidationError, match="contain a cycle"):
        ProjectCDConfigurationWrite.model_validate(
            {
                "environments": ["dev"],
                "component_ids": [first, second],
                "bindings": [_binding("dev", first), _binding("dev", second)],
                "dependencies": [
                    {"component_id": first, "depends_on_component_id": second},
                    {"component_id": second, "depends_on_component_id": first},
                ],
            }
        )


def test_shared_database_requires_one_declared_owner() -> None:
    first, second = uuid4(), uuid4()
    with pytest.raises(ValidationError, match="must be declared by its owner"):
        ProjectCDConfigurationWrite.model_validate(
            {
                "environments": ["dev"],
                "component_ids": [first, second],
                "bindings": [
                    _binding("dev", first, database="db-a", owner=first),
                    _binding("dev", second, database="db-a", owner=first),
                ],
            }
        )


def test_bundle_rejects_duplicate_component_release() -> None:
    component = uuid4()
    item = BundleItem(
        component_id=component,
        pipeline_id=uuid4(),
        release_id=uuid4(),
        source_commit="a" * 40,
        registry_resource_id="/registries/shared",
        image_reference="registry/service@sha256:" + "a" * 64,
        image_digest="a" * 64,
        evidence=("image", "test_result", "security_result"),
    )
    with pytest.raises(DomainValidationError, match="one release per component"):
        ProjectReleaseBundle(
            organization_id=uuid4(),
            project_id=uuid4(),
            version=1,
            items=(item, item),
            eligibility="eligible",
            created_by_user_id=uuid4(),
        )


def test_cd_configuration_allows_authorized_cross_group_environment() -> None:
    organization_id, project_id, pipeline_id, component_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    environment_id = (
        "/subscriptions/sub/resourceGroups/other-rg/providers/"
        "Microsoft.App/managedEnvironments/dev"
    )
    app_id = (
        "/subscriptions/sub/resourceGroups/dev-rg/providers/"
        "Microsoft.App/containerApps/api"
    )
    registry_id = (
        "/subscriptions/sub/resourceGroups/dev-rg/providers/"
        "Microsoft.ContainerRegistry/registries/shared"
    )

    class Projects:
        @staticmethod
        def get_for_organization(requested_project, requested_org):
            assert (requested_project, requested_org) == (project_id, organization_id)
            return object()

    class Pipelines:
        @staticmethod
        def list(requested_project, _offset, _limit):
            assert requested_project == project_id
            return [SimpleNamespace(id=pipeline_id)], 1

        @staticmethod
        def get(requested_pipeline):
            assert requested_pipeline == pipeline_id
            return SimpleNamespace(id=pipeline_id, project_id=project_id)

    class Components:
        @staticmethod
        def list(requested_pipeline, _offset, _limit):
            assert requested_pipeline == pipeline_id
            return [SimpleNamespace(id=component_id)], 1

    class Azure:
        @staticmethod
        def get(requested_org, _connection):
            assert requested_org == organization_id
            return object()

        @staticmethod
        def resource_groups(*_args):
            return (
                AzureResource(
                    "/resourceGroups/dev-rg",
                    "dev-rg",
                    "resourceGroup",
                    resource_group="dev-rg",
                ),
            )

        @staticmethod
        def container_app_environments(*_args):
            return (
                AzureResource(
                    environment_id,
                    "dev",
                    "managedEnvironment",
                    resource_group="other-rg",
                ),
            )

        @staticmethod
        def container_apps(*_args):
            return (
                AzureResource(
                    app_id,
                    "api",
                    "containerApp",
                    resource_group="dev-rg",
                    properties={"environmentId": environment_id},
                ),
            )

        @staticmethod
        def registries(*_args):
            return (
                AzureResource(
                    registry_id, "shared", "registry", resource_group="dev-rg"
                ),
            )

    payload = ProjectCDConfigurationWrite.model_validate(
        {
            "environments": ["dev"],
            "component_ids": [component_id],
            "bindings": [
                {
                    **_binding("dev", component_id),
                    "azure_connection_id": uuid4(),
                    "subscription_id": "sub",
                    "resource_group": "dev-rg",
                    "managed_environment_resource_id": environment_id,
                    "container_app_resource_id": app_id,
                    "registry_resource_id": registry_id,
                    "identity_resource_ids": ["system-environment"],
                }
            ],
        }
    )
    service = ProjectDeliveryService(
        InMemoryProjectDeliveryStore(),
        Projects(),
        Pipelines(),
        Components(),
        None,
        Azure(),
    )

    saved = service.publish_configuration(organization_id, project_id, uuid4(), payload)

    assert saved.bindings[0]["managed_environment_resource_id"] == environment_id
    assert saved.bindings[0]["identity_resource_ids"] == ["system-environment"]
