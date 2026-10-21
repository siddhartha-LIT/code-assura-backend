import sys
from dataclasses import dataclass
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.auth.dependencies import get_authenticated_principal
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.core.container import ApplicationContainer
from app.crud.memory import (
    InMemoryPipelineComponentRepository,
    InMemoryPipelineConfigRepository,
    InMemoryPipelineRepository,
    InMemoryPipelineRunRepository,
    InMemoryProjectRepository,
    InMemoryResolvedDefinitionRepository,
)
from app.main import create_app
from app.services import (
    PipelineComponentService,
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
)
from app.services.execution import LocalProcessExecutor, LocalRunWorkspace
from app.services.execution.engine import (
    PipelineExecutionEngine,
    PipelineExecutionService,
)
from app.services.resolvers import StandardTemplateResolver


@dataclass(frozen=True)
class PipelineSeed:
    project_id: str
    pipeline_id: str


@dataclass
class Task4Harness:
    client: TestClient
    container: ApplicationContainer

    def create_pipeline(self, suffix: str) -> PipelineSeed:
        project = self.client.post(
            "/api/v1/projects",
            json={"name": f"Task 4 Project {suffix}"},
        ).json()
        pipeline = self.client.post(
            f"/api/v1/projects/{project['id']}/pipelines",
            json={"name": f"Task 4 Pipeline {suffix}"},
        ).json()
        return PipelineSeed(project["id"], pipeline["id"])

    def publish(self, seed: PipelineSeed, configuration: dict):
        return self.client.post(
            f"/api/v1/pipelines/{seed.pipeline_id}/config-versions",
            json={
                "definition_mode": "STANDARD_TEMPLATE",
                "configuration": configuration,
            },
        )


def command_operation(*argv: str, timeout_seconds: int | None = 30) -> dict:
    operation = {"type": "command", "argv": list(argv)}
    if timeout_seconds is not None:
        operation["timeout_seconds"] = timeout_seconds
    return operation


def valid_configuration() -> dict:
    return {
        "stages": [
            {
                "id": "banana-validation",
                "name": "Banana Validation",
                "order": 17,
                "depends_on": [],
                "steps": [
                    {
                        "id": "random-python-check",
                        "name": "Random Python Check",
                        "order": 8,
                        "depends_on": [],
                        "operation": command_operation(sys.executable, "--version"),
                    },
                    {
                        "id": "dependent-random-check",
                        "name": "Dependent Random Check",
                        "order": 2,
                        "depends_on": ["random-python-check"],
                        "operation": command_operation(
                            sys.executable,
                            "-c",
                            "print('dependent step works')",
                        ),
                    },
                ],
            },
            {
                "id": "manager-demo-whatever",
                "name": "Manager Demo Whatever",
                "order": 3,
                "depends_on": ["banana-validation"],
                "steps": [
                    {
                        "id": "execution-proof",
                        "name": "Execution Proof",
                        "order": 0,
                        "depends_on": [],
                        "operation": command_operation(
                            sys.executable,
                            "-c",
                            "print('real pipeline works')",
                        ),
                    }
                ],
            },
        ]
    }


@pytest.fixture
def task4_harness(tmp_path) -> Task4Harness:
    projects = InMemoryProjectRepository()
    pipelines = InMemoryPipelineRepository()
    components = InMemoryPipelineComponentRepository()
    configs = InMemoryPipelineConfigRepository()
    definitions = InMemoryResolvedDefinitionRepository()
    runs = InMemoryPipelineRunRepository()
    container = ApplicationContainer(
        projects=ProjectService(projects),
        pipelines=PipelineService(pipelines, projects),
        pipeline_configs=PipelineConfigService(
            configs, definitions, pipelines, StandardTemplateResolver()
        ),
        pipeline_components=PipelineComponentService(components, pipelines),
        pipeline_runs=PipelineRunService(runs, pipelines, configs, definitions),
        pipeline_execution=PipelineExecutionService(
            runs,
            PipelineExecutionEngine(
                LocalProcessExecutor(),
                LocalRunWorkspace(tmp_path),
            ),
        ),
    )
    principal = AuthenticatedPrincipal(
        subject="task4-owner",
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=UUID("00000000-0000-0000-0000-000000000102"),
        organization_id=UUID("00000000-0000-0000-0000-000000000202"),
        roles=frozenset({Role.ORGANIZATION_OWNER.value}),
    )
    app = create_app(container)
    app.dependency_overrides[get_authenticated_principal] = lambda: principal
    client = TestClient(app)
    yield Task4Harness(client, container)
    client.close()
