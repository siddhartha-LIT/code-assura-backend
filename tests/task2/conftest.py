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
from app.domain.pipelines.definitions import (
    ControlledCommand,
    StageDefinition,
    StepDefinition,
)
from app.main import create_app
from app.services import (
    PipelineComponentService,
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
)
from app.services.resolvers import StandardTemplateResolver


@dataclass(frozen=True)
class SeededPipeline:
    project_id: UUID
    pipeline_id: UUID
    config_version_id: UUID
    resolved_definition_id: UUID | None


@dataclass
class Task2Harness:
    container: ApplicationContainer
    client: TestClient
    run_store: InMemoryPipelineRunRepository
    principal: AuthenticatedPrincipal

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
        pipeline = self.client.post(
            f"/api/v1/projects/{project['id']}/pipelines",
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
    )
    principal = AuthenticatedPrincipal(
        subject="task2-owner",
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=UUID("00000000-0000-0000-0000-000000000101"),
        organization_id=UUID("00000000-0000-0000-0000-000000000201"),
        roles=frozenset({Role.ORGANIZATION_OWNER.value}),
    )
    app = create_app(container)
    app.dependency_overrides[get_authenticated_principal] = lambda: principal
    client = TestClient(app)
    yield Task2Harness(
        container=container,
        client=client,
        run_store=runs,
        principal=principal,
    )
    client.close()
