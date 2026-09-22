from collections.abc import Callable
from uuid import uuid4

import pytest

from app.domain.pipelines.definitions import (
    BuiltInActionReference,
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

StageSpec = tuple[str, tuple[str, ...], tuple[str, ...]]


@pytest.fixture
def run_factory() -> Callable[..., PipelineRun]:
    def make_run(
        stage_specs: tuple[StageSpec, ...] = (("compile-anything", (), ("do-it",)),),
        *,
        run_status: ExecutionStatus = ExecutionStatus.PENDING,
        stage_statuses: dict[str, ExecutionStatus] | None = None,
        step_statuses: dict[tuple[str, str], ExecutionStatus] | None = None,
        source_commit: str | None = "abc123",
    ) -> PipelineRun:
        stage_statuses = stage_statuses or {}
        step_statuses = step_statuses or {}
        pipeline_id = uuid4()
        config = PipelineConfigVersion(
            pipeline_id=pipeline_id,
            version=1,
            definition_mode=PipelineDefinitionMode.STANDARD_TEMPLATE,
            canonical_definition="{}",
            content_hash="config-hash",
        )
        stage_definitions = tuple(
            StageDefinition(
                stage_id=stage_id,
                name=stage_id.replace("-", " ").title(),
                order=stage_order,
                depends_on=dependencies,
                steps=tuple(
                    StepDefinition(
                        step_id=step_id,
                        name=step_id.replace("-", " ").title(),
                        order=step_order,
                        operation=BuiltInActionReference(
                            action_name=f"test.{step_id}", action_version="1"
                        ),
                    )
                    for step_order, step_id in enumerate(step_ids)
                ),
            )
            for stage_order, (stage_id, dependencies, step_ids) in enumerate(
                stage_specs
            )
        )
        definition = ResolvedPipelineDefinition(
            config_version_id=config.id,
            content_hash="resolved-hash",
            stages=stage_definitions,
        )
        run_id = uuid4()
        stage_runs: list[StageRun] = []
        for stage_definition in definition.stages:
            stage_run_id = uuid4()
            step_runs = tuple(
                StepRun(
                    stage_run_id=stage_run_id,
                    step_definition_id=step.step_id,
                    status=step_statuses.get(
                        (stage_definition.stage_id, step.step_id),
                        ExecutionStatus.PENDING,
                    ),
                )
                for step in stage_definition.steps
            )
            stage_runs.append(
                StageRun(
                    id=stage_run_id,
                    pipeline_run_id=run_id,
                    stage_definition_id=stage_definition.stage_id,
                    steps=step_runs,
                    status=stage_statuses.get(
                        stage_definition.stage_id, ExecutionStatus.PENDING
                    ),
                )
            )
        return PipelineRun(
            id=run_id,
            pipeline_id=pipeline_id,
            config_version=config,
            resolved_definition=definition,
            stages=tuple(stage_runs),
            source_commit=source_commit,
            status=run_status,
        )

    return make_run

