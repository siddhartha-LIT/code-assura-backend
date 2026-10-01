from dataclasses import dataclass
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.adapters.memory.repositories import (
    InMemoryPipelineComponentRepository,
    InMemoryPipelineConfigRepository,
    InMemoryPipelineRepository,
    InMemoryPipelineRunRepository,
    InMemoryProjectRepository,
    InMemoryRepositoryConnectionRepository,
    InMemoryRepositoryCredentialRepository,
    InMemoryResolvedDefinitionRepository,
)
from app.application.container import ApplicationContainer
from app.application.credential_encryption import CredentialCipher
from app.application.repository_integrations import RepositoryIntegrationService
from app.application.repository_providers import RepositoryProviderValidator
from app.application.resolvers import StandardTemplateResolver
from app.application.services import (
    PipelineComponentService,
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
    RepositoryConnectionService,
)
from app.domain.pipelines.definitions import (
    ControlledCommand,
    StageDefinition,
    StepDefinition,
)
from app.main import create_app


@dataclass(frozen=True)
class SeededPipeline:
    project_id: UUID
    repository_id: UUID
    pipeline_id: UUID
    config_version_id: UUID
    resolved_definition_id: UUID | None


@dataclass
class Task2Harness:
    container: ApplicationContainer
    client: TestClient
    run_store: InMemoryPipelineRunRepository

    def seed_pipeline(
        self,
        *,
        stages: tuple[StageDefinition, ...] | None = None,
        suffix: str = "one",
    ) -> SeededPipeline:
        project = self.client.post(
            "/api/v1/projects",
            json={"name": f"Project {suffix}", "description": "API test project"},
        ).json()
        repository = self.client.post(
            f"/api/v1/projects/{project['id']}/repositories",
            json={
                "provider": "generic-scm",
                "external_id": f"repo-{suffix}",
                "full_name": f"team/repository-{suffix}",
                "default_branch": "trunk",
                "repository_url": f"https://example.invalid/team/repository-{suffix}",
            },
        ).json()
        pipeline = self.client.post(
            f"/api/v1/repositories/{repository['id']}/pipelines",
            json={"name": f"Pipeline {suffix}", "description": "Data driven"},
        ).json()
        config = self.client.post(
            f"/api/v1/pipelines/{pipeline['id']}/config-versions",
            json={
                "definition_mode": "STANDARD_TEMPLATE",
                "configuration": stages_configuration(stages or arbitrary_stages()),
            },
        ).json()
        resolved = self.container.pipeline_configs.get_resolved_definition(
            UUID(config["id"])
        )

        return SeededPipeline(
            project_id=UUID(project["id"]),
            repository_id=UUID(repository["id"]),
            pipeline_id=UUID(pipeline["id"]),
            config_version_id=UUID(config["id"]),
            resolved_definition_id=resolved.id,
        )


def arbitrary_stages() -> tuple[StageDefinition, ...]:
    return (
        StageDefinition(
            stage_id="assemble-nebula",
            name="Assemble Nebula",
            order=10,
            steps=(
                StepDefinition(
                    step_id="collect-stardust",
                    name="Collect Stardust",
                    order=5,
                    operation=ControlledCommand(("tool", "collect-stardust")),
                ),
                StepDefinition(
                    step_id="shape-orbit",
                    name="Shape Orbit",
                    order=9,
                    depends_on=("collect-stardust",),
                    operation=ControlledCommand(("tool", "shape-orbit")),
                ),
            ),
        ),
        StageDefinition(
            stage_id="observe-aurora",
            name="Observe Aurora",
            order=40,
            depends_on=("assemble-nebula",),
            steps=(
                StepDefinition(
                    step_id="record-spectrum",
                    name="Record Spectrum",
                    order=2,
                    operation=ControlledCommand(("tool", "record-spectrum")),
                ),
            ),
        ),
    )


def stages_configuration(
    stages: tuple[StageDefinition, ...],
) -> dict[str, list[dict]]:
    return {
        "stages": [
            {
                "id": stage.stage_id,
                "name": stage.name,
                "order": stage.order,
                "depends_on": list(stage.depends_on),
                "steps": [
                    {
                        "id": step.step_id,
                        "name": step.name,
                        "order": step.order,
                        "depends_on": list(step.depends_on),
                        "operation": {
                            "type": "command",
                            "argv": list(step.operation.argv),
                            "working_directory": step.operation.working_directory,
                            "timeout_seconds": step.operation.timeout_seconds,
                        },
                    }
                    for step in stage.steps
                ],
            }
            for stage in stages
        ]
    }


@pytest.fixture
def harness() -> Task2Harness:
    projects = InMemoryProjectRepository()
    repositories = InMemoryRepositoryConnectionRepository()
    credentials = InMemoryRepositoryCredentialRepository()
    pipelines = InMemoryPipelineRepository()
    components = InMemoryPipelineComponentRepository()
    configs = InMemoryPipelineConfigRepository()
    definitions = InMemoryResolvedDefinitionRepository()
    runs = InMemoryPipelineRunRepository()
    container = ApplicationContainer(
        projects=ProjectService(projects),
        repositories=RepositoryConnectionService(repositories, pipelines),
        pipelines=PipelineService(pipelines, projects),
        pipeline_configs=PipelineConfigService(
            configs, definitions, pipelines, StandardTemplateResolver()
        ),
        pipeline_components=PipelineComponentService(components, pipelines),
        pipeline_runs=PipelineRunService(runs, pipelines, configs, definitions),
        repository_integrations=RepositoryIntegrationService(
            pipelines,
            credentials,
            repositories,
            CredentialCipher("MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="),
            RepositoryProviderValidator(),
        ),
    )
    client = TestClient(create_app(container))
    yield Task2Harness(container=container, client=client, run_store=runs)
    client.close()
