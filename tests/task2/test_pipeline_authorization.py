from uuid import uuid4

from app.auth.dependencies import get_authenticated_principal
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role


def _principal(role: Role, organization_id):
    return AuthenticatedPrincipal(
        subject=f"{role.value}-{organization_id}",
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({role.value}),
    )


def _authenticate(harness, principal) -> None:
    harness.client.app.dependency_overrides[get_authenticated_principal] = (
        lambda: principal
    )


def _create_pipeline_slice(harness, owner):
    _authenticate(harness, owner)
    project = harness.client.post(
        "/api/v1/projects", json={"name": f"Project {uuid4()}"}
    ).json()
    pipeline = harness.client.post(
        f"/api/v1/projects/{project['id']}/pipelines",
        json={"name": "Authorized pipeline"},
    ).json()
    config = harness.client.post(
        f"/api/v1/pipelines/{pipeline['id']}/config-versions",
        json={
            "definition_mode": "STANDARD_TEMPLATE",
            "configuration": {
                "stages": [
                    {
                        "id": "authorization-check",
                        "name": "Authorization Check",
                        "order": 1,
                        "steps": [
                            {
                                "id": "no-execution",
                                "name": "No Execution",
                                "order": 1,
                                "operation": {
                                    "type": "command",
                                    "argv": ["tool", "not-executed"],
                                },
                            }
                        ],
                    }
                ]
            },
        },
    ).json()
    run = harness.client.post(
        f"/api/v1/pipelines/{pipeline['id']}/runs",
        json={"config_version_id": config["id"]},
    ).json()
    return project, pipeline, config, run


def test_cross_tenant_pipeline_resources_return_not_found(harness) -> None:
    owner_a = _principal(Role.ORGANIZATION_OWNER, uuid4())
    owner_b = _principal(Role.ORGANIZATION_OWNER, uuid4())
    project, pipeline, config, run = _create_pipeline_slice(harness, owner_a)
    _authenticate(harness, owner_b)

    paths = (
        f"/api/v1/projects/{project['id']}/pipelines",
        f"/api/v1/pipelines/{pipeline['id']}",
        f"/api/v1/pipelines/{pipeline['id']}/config-versions",
        f"/api/v1/pipeline-config-versions/{config['id']}",
        f"/api/v1/ci-pipeline/component/{pipeline['id']}",
        f"/api/v1/ci-pipeline/triggers/{pipeline['id']}",
        f"/api/v1/pipelines/{pipeline['id']}/repository-credentials",
        f"/api/v1/pipelines/{pipeline['id']}/repositories",
        f"/api/v1/pipelines/{pipeline['id']}/runs",
        f"/api/v1/runs/{run['id']}",
        f"/api/v1/runs/{run['id']}/logs",
        f"/api/v1/runs/{run['id']}/stages",
        f"/api/v1/runs/{run['id']}/artifacts",
    )
    for path in paths:
        assert harness.client.get(path).status_code == 404, path
    assert (
        harness.client.post(f"/api/v1/runs/{run['id']}/execute").status_code
        == 404
    )


def test_pipeline_roles_and_execution_are_enforced_without_execution(harness) -> None:
    organization_id = uuid4()
    owner = _principal(Role.ORGANIZATION_OWNER, organization_id)
    project, pipeline, _config, run = _create_pipeline_slice(harness, owner)

    developer = _principal(Role.DEVELOPER, organization_id)
    _authenticate(harness, developer)
    assert harness.client.get(f"/api/v1/pipelines/{pipeline['id']}").status_code == 200
    assert (
        harness.client.post(
            f"/api/v1/projects/{project['id']}/pipelines",
            json={"name": "Denied pipeline"},
        ).status_code
        == 403
    )
    assert (
        harness.client.post(f"/api/v1/runs/{run['id']}/execute").status_code
        == 403
    )

    devops = _principal(Role.DEVOPS_ENGINEER, organization_id)
    _authenticate(harness, devops)
    created = harness.client.post(
        f"/api/v1/projects/{project['id']}/pipelines",
        json={"name": "DevOps pipeline"},
    )
    assert created.status_code == 201
    # The authorization gate succeeds, but the test container has no executor.
    assert (
        harness.client.post(f"/api/v1/runs/{run['id']}/execute").status_code
        == 409
    )


def test_pipeline_endpoints_require_authentication(harness) -> None:
    _authenticate(harness, harness.principal)
    project, pipeline, _config, _run = _create_pipeline_slice(
        harness, harness.principal
    )
    harness.client.app.dependency_overrides.pop(get_authenticated_principal)
    assert harness.client.get(f"/api/v1/pipelines/{pipeline['id']}").status_code == 401
    assert (
        harness.client.get(
            f"/api/v1/projects/{project['id']}/pipelines"
        ).status_code
        == 401
    )


def test_pipeline_under_legacy_unowned_project_is_hidden(harness) -> None:
    legacy_project = harness.container.projects.create("Legacy pipeline project")
    legacy_pipeline = harness.container.pipelines.create(
        legacy_project.id, "Legacy pipeline"
    )
    _authenticate(
        harness, _principal(Role.ORGANIZATION_OWNER, uuid4())
    )
    assert (
        harness.client.get(f"/api/v1/pipelines/{legacy_pipeline.id}").status_code
        == 404
    )
    assert (
        harness.client.get(
            f"/api/v1/projects/{legacy_project.id}/pipelines"
        ).status_code
        == 404
    )
