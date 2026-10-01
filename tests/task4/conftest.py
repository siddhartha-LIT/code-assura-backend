import sys
from dataclasses import dataclass

import pytest
from app.adapters.execution import LocalProcessExecutor, LocalRunWorkspace
from app.adapters.memory.repositories import (
    InMemoryPipelineComponentRepository,
    InMemoryPipelineConfigRepository,
    InMemoryPipelineRepository,
    InMemoryPipelineRunRepository,
    InMemoryProjectRepository,
    InMemoryRepositoryConnectionRepository,
    InMemoryResolvedDefinitionRepository,
)
from app.application.container import ApplicationContainer
from app.application.execution import PipelineExecutionEngine, PipelineExecutionService
from app.application.resolvers import StandardTemplateResolver
from app.application.services import (
    PipelineComponentService,
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
    RepositoryConnectionService,
)
from app.main import create_app
from fastapi.testclient import TestClient


@dataclass(frozen=True)
class PipelineSeed:
    project_id: str
    repository_id: str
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
        repository = self.client.post(
            f"/api/v1/projects/{project['id']}/repositories",
            json={
                "provider": "generic-scm",
                "external_id": f"task4-{suffix}",
                "full_name": f"team/task4-{suffix}",
                "default_branch": "main",
            },
        ).json()
        pipeline = self.client.post(
            f"/api/v1/repositories/{repository['id']}/pipelines",
            json={"name": f"Task 4 Pipeline {suffix}"},
        ).json()
        return PipelineSeed(project["id"], repository["id"], pipeline["id"])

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
    repositories = InMemoryRepositoryConnectionRepository()
    pipelines = InMemoryPipelineRepository()
    components = InMemoryPipelineComponentRepository()
    configs = InMemoryPipelineConfigRepository()
    definitions = InMemoryResolvedDefinitionRepository()
    runs = InMemoryPipelineRunRepository()
    container = ApplicationContainer(
        projects=ProjectService(projects),
        repositories=RepositoryConnectionService(repositories, projects),
        pipelines=PipelineService(pipelines, repositories),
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
    client = TestClient(create_app(container))
    yield Task4Harness(client, container)
    client.close()
