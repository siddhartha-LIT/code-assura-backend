from collections.abc import Callable
from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ControlledCommand,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.runs.models import PipelineRun


def test_definition_supports_arbitrary_stage_names_orders_and_operations() -> None:
    analysis = StageDefinition(
        stage_id="deep-quality-analysis",
        name="Deep Quality Analysis",
        order=73,
        steps=(
            StepDefinition(
                step_id="run-quality-tool",
                name="Run Quality Tool",
                order=8,
                operation=BuiltInActionReference(
                    action_name="quality.future-tool", action_version="2"
                ),
            ),
        ),
    )
    experiments = StageDefinition(
        stage_id="team-specific-experiments",
        name="Team Specific Experiments",
        order=11,
        depends_on=("deep-quality-analysis",),
        steps=(
            StepDefinition(
                step_id="custom-check",
                name="Custom Check",
                order=42,
                operation=ControlledCommand(
                    argv=("python", "-m", "custom_check"),
                    working_directory="services/example",
                    timeout_seconds=120,
                ),
            ),
        ),
    )

    definition = ResolvedPipelineDefinition(
        config_version_id=uuid4(),
        content_hash="arbitrary-topology",
        stages=(analysis, experiments),
    )

    assert [stage.stage_id for stage in definition.stages] == [
        "deep-quality-analysis",
        "team-specific-experiments",
    ]
    assert [stage.order for stage in definition.stages] == [73, 11]
    assert isinstance(
        definition.stage("team-specific-experiments").steps[0].operation,
        ControlledCommand,
    )
    with pytest.raises(FrozenInstanceError):
        definition.stages = ()  # type: ignore[misc]


def test_pipeline_run_accepts_arbitrary_stage_identifiers(
    run_factory: Callable[..., PipelineRun],
) -> None:
    run = run_factory(
        (
            ("unit-test-anything", (), ("pytest-fast",)),
            ("generate-bom", ("unit-test-anything",), ("create-bom",)),
            ("organization-gate-47", ("generate-bom",), ("evaluate",)),
        )
    )

    assert [stage.stage_definition_id for stage in run.stages] == [
        "unit-test-anything",
        "generate-bom",
        "organization-gate-47",
    ]


def test_definition_rejects_missing_stage_dependency() -> None:
    stage = StageDefinition(
        stage_id="custom",
        name="Custom",
        order=0,
        depends_on=("missing",),
        steps=(
            StepDefinition(
                step_id="one",
                name="One",
                order=0,
                operation=BuiltInActionReference("test.one", "1"),
            ),
        ),
    )

    with pytest.raises(DomainValidationError, match="missing dependencies"):
        ResolvedPipelineDefinition(
            config_version_id=uuid4(),
            content_hash="invalid",
            stages=(stage,),
        )


def test_definition_rejects_stage_dependency_cycle() -> None:
    action = BuiltInActionReference("test.noop", "1")
    first = StageDefinition(
        stage_id="first",
        name="First",
        order=0,
        depends_on=("second",),
        steps=(StepDefinition("a", "A", 0, action),),
    )
    second = StageDefinition(
        stage_id="second",
        name="Second",
        order=1,
        depends_on=("first",),
        steps=(StepDefinition("b", "B", 0, action),),
    )

    with pytest.raises(DomainValidationError, match="dependency cycle"):
        ResolvedPipelineDefinition(
            config_version_id=uuid4(),
            content_hash="cycle",
            stages=(first, second),
        )


def test_stage_rejects_missing_step_dependency() -> None:
    with pytest.raises(DomainValidationError, match="missing dependencies"):
        StageDefinition(
            stage_id="custom",
            name="Custom",
            order=0,
            steps=(
                StepDefinition(
                    step_id="only",
                    name="Only",
                    order=0,
                    depends_on=("absent",),
                    operation=BuiltInActionReference("test.only", "1"),
                ),
            ),
        )
