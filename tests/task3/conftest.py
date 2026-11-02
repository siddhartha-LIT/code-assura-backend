from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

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
from app.crud.memory_execution import InMemoryExecutionQueueStore
from app.domain.pipelines.definitions import (
    ControlledCommand,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.pipelines.models import (
    PipelineConfigVersion,
    PipelineDefinitionMode,
)
from app.domain.runs.models import PipelineRun, StageRun, StepRun
from app.domain.runs.status import ExecutionStatus
from app.main import create_app
from app.services import (
    PipelineComponentService,
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
)
from app.services.execution import LocalRunWorkspace
from app.services.execution.engine import (
    CommandExecutionResult,
    PipelineExecutionEngine,
    PipelineExecutionService,
)
from app.services.execution_queue_service import ExecutionQueueService
from app.services.resolvers import StandardTemplateResolver

TEST_ORGANIZATION_ID = UUID("00000000-0000-0000-0000-000000000401")


class ReadyRunner:
    def require_ready(self, organization_id: UUID) -> None:
        assert organization_id == TEST_ORGANIZATION_ID

    def require_capabilities(
        self, organization_id: UUID, _required: frozenset[str]
    ) -> None:
        assert organization_id == TEST_ORGANIZATION_ID


def command_step(
    step_id: str,
    *,
    order: int = 0,
    depends_on: tuple[str, ...] = (),
    argv: tuple[str, ...] | None = None,
    continue_on_error: bool = False,
) -> StepDefinition:
    return StepDefinition(
        step_id=step_id,
        name=f"Arbitrary {step_id}",
        order=order,
        depends_on=depends_on,
        operation=ControlledCommand(argv or ("tool", step_id)),
        continue_on_error=continue_on_error,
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
    failing_steps: set[str] | None = None
    calls: list[str] | None = None
    last_result: CommandExecutionResult | None = None

    def __post_init__(self) -> None:
        self.calls = [] if self.calls is None else self.calls

    async def execute(
        self,
        command: ControlledCommand,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
    ) -> CommandExecutionResult:
        step_id = command.argv[-1]
        self.calls.append(step_id)
        started = datetime.now(UTC)
        failed = step_id == self.failing_step or step_id in (
            self.failing_steps or set()
        )
        self.last_result = CommandExecutionResult(
            stdout=f"partial {step_id}\n" if failed else f"completed {step_id}\n",
            stderr=f"failed {step_id}\n" if failed else "",
            exit_code=9 if failed else 0,
            started_at=started,
            finished_at=datetime.now(UTC),
        )
        if on_output is not None:
            on_output("stdout", self.last_result.stdout)
            if self.last_result.stderr:
                on_output("stderr", self.last_result.stderr)
        return self.last_result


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
    execution_queue: ExecutionQueueService
    workspace_root: Path

    def seed(self, stages: tuple[StageDefinition, ...], suffix: str = "api"):
        project = self.container.projects.create_for_organization(
            TEST_ORGANIZATION_ID, f"Task 3 {suffix}"
        )
        pipeline = self.container.pipelines.create(
            project.id, f"Task 3 Pipeline {suffix}"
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
    pipelines = InMemoryPipelineRepository()
    components = InMemoryPipelineComponentRepository()
    configs = InMemoryPipelineConfigRepository()
    definitions = InMemoryResolvedDefinitionRepository()
    runs = InMemoryPipelineRunRepository()
    executor = RecordingExecutor()
    execution_queue = ExecutionQueueService(InMemoryExecutionQueueStore())
    workspace = LocalRunWorkspace(tmp_path)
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
            PipelineExecutionEngine(executor, workspace),
            workspaces=workspace,
        ),
        execution_queue=execution_queue,
        runner_readiness=ReadyRunner(),
    )
    app = create_app(container)
    app.dependency_overrides[get_authenticated_principal] = lambda: (
        AuthenticatedPrincipal(
            subject="task3-devops",
            issuer="https://tests.orvion.invalid",
            actor_type=ActorType.USER,
            user_id=UUID("00000000-0000-0000-0000-000000000402"),
            organization_id=TEST_ORGANIZATION_ID,
            roles=frozenset({Role.DEVOPS_ENGINEER.value}),
        )
    )
    client = TestClient(app)
    yield ExecutionApiHarness(client, container, executor, execution_queue, tmp_path)
    client.close()
