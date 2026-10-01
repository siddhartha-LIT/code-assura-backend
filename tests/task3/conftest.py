from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from app.adapters.execution import LocalRunWorkspace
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
from app.application.execution import (
    CommandExecutionResult,
    PipelineExecutionEngine,
    PipelineExecutionService,
)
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
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.pipelines.models import PipelineConfigVersion, PipelineDefinitionMode
from app.domain.runs.models import PipelineRun, StageRun, StepRun
from app.domain.runs.status import ExecutionStatus
from app.main import create_app
from fastapi.testclient import TestClient


def command_step(
    step_id: str,
    *,
    order: int = 0,
    depends_on: tuple[str, ...] = (),
    argv: tuple[str, ...] | None = None,
) -> StepDefinition:
    return StepDefinition(
        step_id=step_id,
        name=f"Arbitrary {step_id}",
        order=order,
        depends_on=depends_on,
        operation=ControlledCommand(argv or ("tool", step_id)),
    )


def make_run(
    stages: tuple[StageDefinition, ...],
    *,
    status: ExecutionStatus = ExecutionStatus.PENDING,
) -> PipelineRun:
    pipeline_id = uuid4()
    config = PipelineConfigVersion(
        pipeline_id=pipeline_id,
        version=1,
        definition_mode=PipelineDefinitionMode.STANDARD_TEMPLATE,
        canonical_definition="{}",
        content_hash="task3-config",
    )
    definition = ResolvedPipelineDefinition(
        config_version_id=config.id,
        content_hash="task3-definition",
        stages=stages,
    )
    run_id = uuid4()
    stage_runs = []
    for stage in stages:
        stage_run_id = uuid4()
        stage_runs.append(
            StageRun(
                id=stage_run_id,
                pipeline_run_id=run_id,
                stage_definition_id=stage.stage_id,
                steps=tuple(
                    StepRun(
                        stage_run_id=stage_run_id,
                        step_definition_id=step.step_id,
                    )
                    for step in stage.steps
                ),
            )
        )
    return PipelineRun(
        id=run_id,
        pipeline_id=pipeline_id,
        config_version=config,
        resolved_definition=definition,
        stages=tuple(stage_runs),
        status=status,
    )


@dataclass
class RecordingExecutor:
    failing_step: str | None = None
    calls: list[str] | None = None

    def __post_init__(self) -> None:
        self.calls = [] if self.calls is None else self.calls

    async def execute(
        self, command: ControlledCommand, workspace: Path
    ) -> CommandExecutionResult:
        step_id = command.argv[-1]
        self.calls.append(step_id)
        started = datetime.now(UTC)
        failed = step_id == self.failing_step
        return CommandExecutionResult(
            stdout="" if failed else f"completed {step_id}\n",
            stderr=f"failed {step_id}\n" if failed else "",
            exit_code=9 if failed else 0,
            started_at=started,
            finished_at=datetime.now(UTC),
        )


@pytest.fixture
def two_stage_run() -> PipelineRun:
    return make_run(
        (
            StageDefinition(
                stage_id="environment-check",
                name="Environment Check",
                order=20,
                steps=(command_step("python-version"),),
            ),
            StageDefinition(
                stage_id="quality-whatever",
                name="Quality Whatever",
                order=5,
                depends_on=("environment-check",),
                steps=(command_step("prove-real-execution"),),
            ),
        )
    )


@dataclass
class ExecutionApiHarness:
    client: TestClient
    container: ApplicationContainer
    executor: RecordingExecutor

    def seed(self, stages: tuple[StageDefinition, ...], suffix: str = "api"):
        project = self.container.projects.create(f"Task 3 {suffix}")
        repository = self.container.repositories.create(
            project.id,
            "generic-scm",
            f"task3-{suffix}",
            f"team/task3-{suffix}",
            "main",
        )
        pipeline = self.container.pipelines.create(
            repository.id, f"Task 3 Pipeline {suffix}"
        )
        config = self.container.pipeline_configs.publish(
            pipeline.id,
            PipelineDefinitionMode.STANDARD_TEMPLATE,
            stage_configuration(stages, suffix),
        )
        definition = self.container.pipeline_configs.get_resolved_definition(config.id)
        return pipeline, config, definition


def stage_configuration(stages: tuple[StageDefinition, ...], suffix: str) -> dict:
    return {
        "suffix": suffix,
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
                        },
                    }
                    for step in stage.steps
                ],
            }
            for stage in stages
        ],
    }


@pytest.fixture
def execution_api_harness(tmp_path) -> ExecutionApiHarness:
    projects = InMemoryProjectRepository()
    repositories = InMemoryRepositoryConnectionRepository()
    pipelines = InMemoryPipelineRepository()
    components = InMemoryPipelineComponentRepository()
    configs = InMemoryPipelineConfigRepository()
    definitions = InMemoryResolvedDefinitionRepository()
    runs = InMemoryPipelineRunRepository()
    executor = RecordingExecutor()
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
            PipelineExecutionEngine(executor, LocalRunWorkspace(tmp_path)),
        ),
    )
    client = TestClient(create_app(container))
    yield ExecutionApiHarness(client, container, executor)
    client.close()
